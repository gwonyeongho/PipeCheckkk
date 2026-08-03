from __future__ import annotations

from io import BytesIO
from pathlib import Path
from time import perf_counter
from typing import Any

from pipecheckkk_ai.models import PerceptionResult


class SegFormerB2Provider:
    name = "segformer-b2"

    def __init__(self, model_dir: Path | None = None) -> None:
        self.model_dir = model_dir or Path(__file__).parents[4] / "models" / "segformer-b2" / "weights"
        self._model: Any = None
        self._processor: Any = None
        self._device = "unloaded"

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def is_downloaded(self) -> bool:
        required = ("config.json", "preprocessor_config.json", "pytorch_model.bin")
        return all((self.model_dir / filename).is_file() for filename in required)

    def load(self) -> None:
        if self.loaded:
            return
        if not self.is_downloaded():
            raise FileNotFoundError(f"SegFormer snapshot is incomplete: {self.model_dir}")

        import torch
        from transformers import AutoImageProcessor, AutoModelForSemanticSegmentation

        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        self._processor = AutoImageProcessor.from_pretrained(
            self.model_dir,
            local_files_only=True,
        )
        self._model = AutoModelForSemanticSegmentation.from_pretrained(
            self.model_dir,
            local_files_only=True,
        ).to(self._device)
        self._model.eval()

    def analyze(self, image_bytes: bytes) -> PerceptionResult:
        import torch
        from PIL import Image

        self.load()
        started = perf_counter()
        image = Image.open(BytesIO(image_bytes)).convert("RGB")
        width, height = image.size
        inputs = self._processor(images=image, return_tensors="pt")
        inputs = {name: tensor.to(self._device) for name, tensor in inputs.items()}
        with torch.inference_mode():
            logits = self._model(**inputs).logits
            logits = torch.nn.functional.interpolate(
                logits,
                size=(height, width),
                mode="bilinear",
                align_corners=False,
            )
            probabilities = logits.softmax(dim=1)
            confidence_map, labels = probabilities.max(dim=1)

        dominant_id = int(torch.mode(labels.flatten()).values.item())
        id_to_label = getattr(self._model.config, "id2label", {})
        top_label = str(id_to_label.get(dominant_id, dominant_id))
        confidence = float(confidence_map.mean().item())
        return PerceptionResult(
            model_name=self.name,
            backend=f"transformers-{self._device}",
            center_error=0.0,
            confidence=confidence,
            latency_ms=(perf_counter() - started) * 1000.0,
            image_width=width,
            image_height=height,
            safe_for_control=False,
            top_label=top_label,
            note=(
                "ADE20K SegFormer-B2 추론은 성공했지만 관로 전용 fine-tuning 전이므로 "
                "mask를 주행 명령에 사용하지 않습니다."
            ),
        )
