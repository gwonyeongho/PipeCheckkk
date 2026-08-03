import importlib.util
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from pipecheckkk_ai.api import create_app
from pipecheckkk_ai.local_planner import LocalFreeSpacePlanner
from pipecheckkk_ai.models import PerceptionResult
from pipecheckkk_ai.perception.yolo import (
    Detection,
    DetectionResult,
    UltralyticsYoloDetector,
    YoloFrame,
    YoloPipeline,
    YoloStreamProducer,
    fuse_yolo_with_depth,
)
from pipecheckkk_ai_v2.router import NavigationRouter, NavigationVersion
from pipecheckkk_ai_v3.adapter import CameraUltrasonicPlannerV3


class FakeDetector:
    name = "fake-yolo"

    def __init__(self, *, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail
        self._guard = threading.Lock()

    def detect(self, image_bytes: bytes) -> YoloFrame:
        with self._guard:
            self.calls += 1
        time.sleep(0.02)
        if self.fail:
            raise RuntimeError("GPU unavailable")
        detection = Detection(
            label="bottle",
            confidence=0.9,
            bbox=(280.0, 250.0, 380.0, 470.0),
            in_path=True,
        )
        return YoloFrame(
            result=DetectionResult(
                detections=[detection],
                path_obstacle_probability=0.9,
                latency_ms=2.5,
                model=self.name,
            ),
            annotated_jpeg=b"annotated-jpeg",
        )


class FakeDepth:
    name = "fake-depth"

    def analyze(self, image_bytes: bytes) -> PerceptionResult:
        assert image_bytes == b"same-jpeg"
        return PerceptionResult(
            model_name=self.name,
            backend="test",
            center_error=0.0,
            confidence=0.9,
            latency_ms=1.0,
            image_width=640,
            image_height=480,
            safe_for_control=True,
            path_blocked_probability=0.1,
            left_free_score=0.9,
            center_free_score=0.9,
            right_free_score=0.9,
            free_space_profile=[0.9] * 9,
            note="depth",
        )


def test_detection_geometry_marks_only_low_corridor_overlaps_as_path_risk() -> None:
    raw = [
        ("center-low", 0.8, (280.0, 260.0, 360.0, 470.0)),
        ("center-high", 0.99, (280.0, 10.0, 360.0, 120.0)),
        ("side-low", 0.95, (0.0, 300.0, 100.0, 470.0)),
    ]

    result = DetectionResult.from_raw(raw, image_width=640, image_height=480, model="test")

    assert [item.in_path for item in result.detections] == [True, False, False]
    assert result.path_obstacle_probability == 0.8


def test_fusion_lowers_every_overlapped_profile_bin_without_mutating_depth() -> None:
    depth = FakeDepth().analyze(b"same-jpeg")
    yolo = DetectionResult.from_raw(
        [("crate", 0.8, (200.0, 250.0, 440.0, 470.0))],
        image_width=640,
        image_height=480,
        model="test",
    )

    fused = fuse_yolo_with_depth(depth, yolo)

    assert depth.free_space_profile == [0.9] * 9
    assert fused.free_space_profile[:2] == [0.9, 0.9]
    assert all(value <= 0.2 for value in fused.free_space_profile[2:7])
    assert fused.free_space_profile[7:] == [0.9, 0.9]
    assert fused.path_blocked_probability == 0.8
    assert fused.model_name == "fake-depth+yolo:test"


def test_pipeline_caches_annotated_jpeg_and_serializes_duplicate_inference() -> None:
    detector = FakeDetector()
    pipeline = YoloPipeline(detector)

    with ThreadPoolExecutor(max_workers=4) as pool:
        frames = list(pool.map(pipeline.process, [b"same-jpeg"] * 4))

    assert detector.calls == 1
    assert {frame.annotated_jpeg for frame in frames} == {b"annotated-jpeg"}
    assert pipeline.status().latest_result is not None
    assert pipeline.status().error is None


def test_stream_producer_runs_once_and_shares_frames_between_viewers() -> None:
    detector = FakeDetector()
    pipeline = YoloPipeline(detector)
    fetched = 0
    guard = threading.Lock()

    def fetch(_url: str) -> bytes:
        nonlocal fetched
        with guard:
            fetched += 1
            return f"frame-{fetched}".encode()

    producer = YoloStreamProducer(
        pipeline,
        fetch,
        "http://camera/snapshot.jpg",
        target_fps=30.0,
    )

    assert producer.start() is True
    assert producer.start() is False
    first = producer.wait_for_frame(after_sequence=0, timeout=1.0)
    assert first is not None
    sequence, jpeg = first

    # Two viewers asking for the same next sequence receive the one shared frame;
    # they do not create per-viewer inference loops.
    with ThreadPoolExecutor(max_workers=2) as pool:
        viewer_frames = list(
            pool.map(
                lambda _index: producer.wait_for_frame(
                    after_sequence=sequence,
                    timeout=1.0,
                ),
                range(2),
            )
        )
    producer.stop()

    assert jpeg == b"annotated-jpeg"
    assert viewer_frames[0] is not None
    assert viewer_frames[0] == viewer_frames[1]
    assert detector.calls == fetched


def test_ultralytics_backend_does_not_import_or_load_model_at_construction() -> None:
    backend = UltralyticsYoloDetector(model="local-model.pt")

    assert backend.loaded is False
    assert backend.model_name == "local-model.pt"
    # The optional package need not be installed for importing/constructing this backend.
    assert importlib.util.find_spec("pipecheckkk_ai.perception.yolo") is not None


def test_ultralytics_annotation_draws_boxes_without_names_or_confidence() -> None:
    import cv2
    import numpy as np

    image = np.zeros((32, 48, 3), dtype=np.uint8)
    encoded, jpeg = cv2.imencode(".jpg", image)
    assert encoded

    class Prediction:
        names: dict[int, str] = {}
        boxes: list[object] = []

        def __init__(self) -> None:
            self.plot_options: dict[str, bool] | None = None

        def plot(self, **options: bool):
            self.plot_options = options
            return image

    prediction = Prediction()

    class Model:
        def predict(self, _image, **_options):
            return [prediction]

    backend = UltralyticsYoloDetector(model="local-model.pt")
    backend._model = Model()

    frame = backend.detect(jpeg.tobytes())

    assert frame.annotated_jpeg
    assert prediction.plot_options == {
        "boxes": True,
        "labels": False,
        "conf": False,
    }


def test_camera_step_fuses_yolo_on_same_jpeg_and_exposes_status() -> None:
    detector = FakeDetector()
    app = create_app(
        perception_provider=FakeDepth(),
        snapshot_fetcher=lambda _url: b"same-jpeg",
        yolo_detector=detector,
    )
    client = TestClient(app)
    client.post("/api/mission/start", json={"area": "yolo slice"})

    response = client.post("/api/drive/camera-step", json={"snapshotUrl": "http://camera/frame"})
    status = client.get("/api/vision/yolo")

    assert response.status_code == 200
    assert response.json()["perception"]["pathBlockedProbability"] == 0.9
    assert detector.calls == 1
    assert status.status_code == 200
    assert status.json()["available"] is True
    assert status.json()["latestResult"]["detections"][0]["inPath"] is True
    assert status.json()["error"] is None


def test_v3_uses_unfused_depth_for_control_while_yolo_status_stays_available() -> None:
    detector = FakeDetector()
    router = NavigationRouter(
        v1=LocalFreeSpacePlanner(),
        v2=None,
        v3=CameraUltrasonicPlannerV3(),
        initial=NavigationVersion.V3,
    )
    app = create_app(
        perception_provider=FakeDepth(),
        snapshot_fetcher=lambda _url: b"same-jpeg",
        yolo_detector=detector,
        navigation_router=router,
    )
    client = TestClient(app)
    client.post("/api/mission/start", json={"area": "v3 depth only"})

    response = client.post(
        "/api/drive/camera-step",
        json={"snapshotUrl": "http://camera/frame", "ultrasonicDistanceM": 0.48},
    )
    status = client.get("/api/vision/yolo").json()

    assert response.status_code == 200
    payload = response.json()
    assert payload["perception"]["modelName"] == "fake-depth"
    assert payload["perception"]["pathBlockedProbability"] == 0.1
    assert payload["command"]["action"] == "AI_LOCAL_PLAN"
    assert detector.calls == 1
    assert status["available"] is True
    assert status["latestResult"]["detections"][0]["label"] == "bottle"


def test_yolo_error_is_reported_but_depth_camera_step_continues() -> None:
    app = create_app(
        perception_provider=FakeDepth(),
        snapshot_fetcher=lambda _url: b"same-jpeg",
        yolo_detector=FakeDetector(fail=True),
    )
    client = TestClient(app)
    client.post("/api/mission/start", json={"area": "fallback"})

    response = client.post("/api/drive/camera-step", json={"snapshotUrl": "http://camera/frame"})
    status = client.get("/api/vision/yolo").json()

    assert response.status_code == 200
    assert response.json()["perception"]["modelName"] == "fake-depth"
    assert status["available"] is False
    assert "GPU unavailable" in status["error"]


def test_yolo_stream_returns_cached_annotated_mjpeg_frame() -> None:
    detector = FakeDetector()
    app = create_app(
        perception_provider=FakeDepth(),
        snapshot_fetcher=lambda _url: b"same-jpeg",
        yolo_detector=detector,
    )
    client = TestClient(app)
    client.post("/api/mission/start", json={"area": "stream"})
    client.post("/api/drive/camera-step", json={"snapshotUrl": "http://camera/frame"})

    with client.stream("GET", "/api/vision/yolo-stream.mjpg?once=true") as response:
        body = b"".join(response.iter_bytes())

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("multipart/x-mixed-replace")
    assert b"Content-Type: image/jpeg" in body
    assert b"annotated-jpeg" in body
