from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pipecheckkk_ai.models import DecisionProposal


def parse_proposal_text(text: str, *, latency_ms: float) -> DecisionProposal:
    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            payload, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        return DecisionProposal.model_validate(
            {
                **payload,
                "modelName": Qwen25Vl3BAwqProvider.name,
                "latencyMs": latency_ms,
            }
        )
    raise ValueError("Qwen response did not contain a valid JSON proposal")


class Qwen25Vl3BAwqProvider:
    name = "qwen2.5-vl-3b-instruct-awq"

    def __init__(self, model_dir: Path | None = None) -> None:
        self.model_dir = model_dir or (
            Path(__file__).parents[4]
            / "models"
            / "qwen2.5-vl-3b-instruct-awq"
            / "weights"
        )
        self._model: Any = None
        self._processor: Any = None

    def is_downloaded(self) -> bool:
        required = ("config.json", "model.safetensors", "preprocessor_config.json")
        return all((self.model_dir / filename).is_file() for filename in required)

    def load(self) -> None:
        if self._model is not None:
            return
        if not self.is_downloaded():
            raise FileNotFoundError(f"Qwen model snapshot is incomplete: {self.model_dir}")
        from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

        self._processor = AutoProcessor.from_pretrained(
            self.model_dir,
            local_files_only=True,
            min_pixels=256 * 28 * 28,
            max_pixels=768 * 28 * 28,
        )
        self._model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
            self.model_dir,
            device_map="auto",
            torch_dtype="auto",
            local_files_only=True,
        )
