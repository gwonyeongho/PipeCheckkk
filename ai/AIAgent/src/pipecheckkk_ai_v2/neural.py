from __future__ import annotations

from pathlib import Path

import torch
from torch import Tensor, nn

from pipecheckkk_ai_v2.policy import PolicyPrediction


FEATURE_COUNT = 12


class NavigationNetwork(nn.Module):
    """Small CPU/GPU policy network for frame-level navigation decisions."""

    def __init__(self, *, feature_count: int = FEATURE_COUNT, hidden_size: int = 64) -> None:
        super().__init__()
        self.layers = nn.Sequential(
            nn.Linear(feature_count, hidden_size),
            nn.ReLU(),
            nn.Linear(hidden_size, hidden_size),
            nn.ReLU(),
            nn.Linear(hidden_size, 6),
        )

    def forward(self, features: Tensor) -> Tensor:
        return self.layers(features)


class TorchPolicyPredictor:
    def __init__(self, model: NavigationNetwork, *, device: str = "cpu") -> None:
        self.device = torch.device(device)
        self.model = model.to(self.device).eval()

    @classmethod
    def from_file(cls, path: str | Path, *, device: str = "cpu") -> "TorchPolicyPredictor":
        weight_path = Path(path).expanduser()
        if not weight_path.is_file():
            raise RuntimeError(f"V2 navigation weight is unavailable: {weight_path}")
        payload = torch.load(weight_path, map_location="cpu", weights_only=True)
        if payload.get("format_version") != 1 or payload.get("feature_count") != FEATURE_COUNT:
            raise RuntimeError("V2 navigation weight format is incompatible")
        model = NavigationNetwork(feature_count=FEATURE_COUNT)
        model.load_state_dict(payload["state_dict"])
        return cls(model, device=device)

    def __call__(self, features: list[float]) -> PolicyPrediction:
        if len(features) != FEATURE_COUNT:
            raise ValueError(f"V2 navigation requires exactly {FEATURE_COUNT} features")
        tensor = torch.tensor(features, dtype=torch.float32, device=self.device).unsqueeze(0)
        with torch.inference_mode():
            output = self.model(tensor)[0]
            steering = torch.tanh(output[0])
            throttle = torch.sigmoid(output[1]) * 0.90
            confidence = torch.sigmoid(output[2])
            scores = torch.softmax(output[3:6], dim=0)
        return PolicyPrediction(
            steering=float(steering.item()),
            throttle=float(throttle.item()),
            confidence=float(confidence.item()),
            left_score=float(scores[0].item()),
            right_score=float(scores[1].item()),
            clear_score=float(scores[2].item()),
        )
