from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Callable, Protocol, Sequence

from pydantic import Field

from pipecheckkk_ai.models import ApiModel, PerceptionResult

BBox = tuple[float, float, float, float]
RawDetection = tuple[str, float, BBox]


class Detection(ApiModel):
    label: str
    confidence: float = Field(ge=0, le=1)
    bbox: BBox
    in_path: bool = False


class DetectionResult(ApiModel):
    detections: list[Detection] = Field(default_factory=list)
    path_obstacle_probability: float = Field(default=0.0, ge=0, le=1)
    latency_ms: float = Field(default=0.0, ge=0)
    model: str
    image_width: int | None = Field(default=None, gt=0)
    image_height: int | None = Field(default=None, gt=0)

    @classmethod
    def from_raw(
        cls,
        raw: Sequence[RawDetection],
        *,
        image_width: int,
        image_height: int,
        model: str,
        latency_ms: float = 0.0,
        corridor_left: float = 0.35,
        corridor_right: float = 0.65,
        low_box_bottom: float = 0.60,
    ) -> "DetectionResult":
        left_edge = image_width * corridor_left
        right_edge = image_width * corridor_right
        low_edge = image_height * low_box_bottom
        detections: list[Detection] = []
        risk = 0.0
        for label, confidence, bbox in raw:
            x1, _y1, x2, y2 = bbox
            in_path = x2 > left_edge and x1 < right_edge and y2 >= low_edge
            item = Detection(
                label=label,
                confidence=confidence,
                bbox=bbox,
                in_path=in_path,
            )
            detections.append(item)
            if in_path:
                risk = max(risk, confidence)
        return cls(
            detections=detections,
            path_obstacle_probability=risk,
            latency_ms=latency_ms,
            model=model,
            image_width=image_width,
            image_height=image_height,
        )


@dataclass(frozen=True)
class YoloFrame:
    result: DetectionResult
    annotated_jpeg: bytes


class YoloDetector(Protocol):
    name: str

    def detect(self, image_bytes: bytes) -> YoloFrame: ...


class YoloStatus(ApiModel):
    available: bool = False
    loaded: bool = False
    model: str
    error: str | None = None
    latest_result: DetectionResult | None = None


class UltralyticsYoloDetector:
    """Lazy Ultralytics adapter. It never downloads a missing model path."""

    name = "ultralytics-yolo"

    def __init__(self, *, model: str | Path, confidence: float = 0.25) -> None:
        self.model_name = str(model)
        self.confidence = confidence
        self._model: object | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        if self._model is not None:
            return
        model_path = Path(self.model_name).expanduser()
        if not model_path.is_file():
            raise RuntimeError(f"YOLO model is unavailable locally: {model_path}")
        try:
            from ultralytics import YOLO
        except ImportError as error:
            raise RuntimeError("ultralytics optional dependency is not installed") from error
        self._model = YOLO(str(model_path))

    def detect(self, image_bytes: bytes) -> YoloFrame:
        import cv2
        import numpy as np

        self.load()
        started = perf_counter()
        image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("snapshot is not a decodable image")
        assert self._model is not None
        predictions = self._model.predict(image, conf=self.confidence, verbose=False)  # type: ignore[attr-defined]
        if not predictions:
            raise RuntimeError("Ultralytics returned no frame result")
        prediction = predictions[0]
        names = prediction.names
        raw: list[RawDetection] = []
        for box in prediction.boxes:
            class_id = int(box.cls[0].item())
            label = str(names[class_id] if isinstance(names, dict) else names[class_id])
            confidence = float(box.conf[0].item())
            coordinates = tuple(float(value) for value in box.xyxy[0].tolist())
            raw.append((label, confidence, coordinates))  # type: ignore[arg-type]
        plotted = prediction.plot(boxes=True, labels=False, conf=False)
        encoded, jpeg = cv2.imencode(".jpg", plotted)
        if not encoded:
            raise RuntimeError("failed to encode annotated YOLO frame")
        height, width = image.shape[:2]
        result = DetectionResult.from_raw(
            raw,
            image_width=width,
            image_height=height,
            model=self.model_name,
            latency_ms=(perf_counter() - started) * 1000.0,
        )
        return YoloFrame(result=result, annotated_jpeg=jpeg.tobytes())


class YoloPipeline:
    """Single-flight detector plus a one-frame content-addressed JPEG cache."""

    def __init__(self, detector: YoloDetector) -> None:
        self.detector = detector
        self._lock = threading.Lock()
        self._digest: bytes | None = None
        self._frame: YoloFrame | None = None
        self._error: str | None = None

    def process(self, image_bytes: bytes) -> YoloFrame:
        digest = hashlib.sha256(image_bytes).digest()
        with self._lock:
            if digest == self._digest and self._frame is not None:
                return self._frame
            try:
                frame = self.detector.detect(image_bytes)
            except Exception as error:
                self._error = str(error)
                raise
            self._digest = digest
            self._frame = frame
            self._error = None
            return frame

    def status(self) -> YoloStatus:
        with self._lock:
            model = getattr(self.detector, "model_name", self.detector.name)
            loaded = bool(getattr(self.detector, "loaded", self._frame is not None))
            return YoloStatus(
                available=self._frame is not None and self._error is None,
                loaded=loaded,
                model=str(model),
                error=self._error,
                latest_result=self._frame.result if self._frame is not None else None,
            )

    def cached_jpeg(self) -> bytes | None:
        with self._lock:
            return self._frame.annotated_jpeg if self._frame is not None else None


class YoloStreamProducer:
    """One fixed-rate inference producer shared by every MJPEG viewer."""

    def __init__(
        self,
        pipeline: YoloPipeline,
        snapshot_fetcher: Callable[[str], bytes],
        snapshot_url: str,
        *,
        target_fps: float = 20.0,
    ) -> None:
        if target_fps <= 0:
            raise ValueError("target_fps must be positive")
        self.pipeline = pipeline
        self.snapshot_fetcher = snapshot_fetcher
        self.snapshot_url = snapshot_url
        self.target_fps = target_fps
        self._condition = threading.Condition()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._sequence = 0
        self._jpeg: bytes | None = None

    def start(self) -> bool:
        with self._condition:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="yolo-stream-producer",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self) -> None:
        self._stop_event.set()
        with self._condition:
            self._condition.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3.0)

    def wait_for_frame(
        self,
        *,
        after_sequence: int,
        timeout: float,
    ) -> tuple[int, bytes] | None:
        with self._condition:
            self._condition.wait_for(
                lambda: self._sequence > after_sequence or self._stop_event.is_set(),
                timeout=timeout,
            )
            if self._sequence <= after_sequence or self._jpeg is None:
                return None
            return self._sequence, self._jpeg

    def _run(self) -> None:
        interval_s = 1.0 / self.target_fps
        while not self._stop_event.is_set():
            started = perf_counter()
            try:
                source = self.snapshot_fetcher(self.snapshot_url)
                frame = self.pipeline.process(source)
                with self._condition:
                    self._sequence += 1
                    self._jpeg = frame.annotated_jpeg
                    self._condition.notify_all()
            except Exception:
                # Pipeline status carries detector failures; retry camera/model recovery.
                pass
            remaining = interval_s - (perf_counter() - started)
            if remaining > 0:
                self._stop_event.wait(remaining)


def fuse_yolo_with_depth(
    depth: PerceptionResult,
    yolo: DetectionResult,
) -> PerceptionResult:
    """Return a YOLO-constrained copy of a depth result; inputs remain unchanged."""
    if len(depth.free_space_profile) != 9:
        return depth.model_copy(deep=True)

    image_width = yolo.image_width or depth.image_width
    image_height = yolo.image_height or depth.image_height
    profile = list(depth.free_space_profile)
    bin_width = image_width / 9.0
    for detection in yolo.detections:
        _x1, _y1, _x2, y2 = detection.bbox
        if y2 < image_height * 0.60:
            continue
        x1 = max(0.0, min(float(image_width), detection.bbox[0]))
        x2 = max(0.0, min(float(image_width), detection.bbox[2]))
        if x2 <= x1:
            continue
        first = min(8, int(x1 / bin_width))
        last = min(8, max(first, int((max(x1, x2 - 1e-9)) / bin_width)))
        ceiling = 1.0 - detection.confidence
        for index in range(first, last + 1):
            profile[index] = min(profile[index], ceiling)

    thirds = [sum(profile[start : start + 3]) / 3.0 for start in (0, 3, 6)]
    path_risk = max(depth.path_blocked_probability, yolo.path_obstacle_probability)
    return depth.model_copy(
        deep=True,
        update={
            "model_name": f"{depth.model_name}+yolo:{yolo.model}",
            "path_blocked_probability": path_risk,
            "left_free_score": thirds[0],
            "center_free_score": thirds[1],
            "right_free_score": thirds[2],
            "free_space_profile": profile,
            "top_label": max(yolo.detections, key=lambda item: item.confidence).label
            if yolo.detections
            else depth.top_label,
            "note": f"{depth.note} YOLO 장애물 위험을 보조 융합했습니다.",
        },
    )
