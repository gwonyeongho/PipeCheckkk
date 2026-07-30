from __future__ import annotations

import math

import pytest
import torch

from pipecheckkk_ai_v2.neural import NavigationNetwork, TorchPolicyPredictor


def test_torch_policy_predictor_loads_weight_and_returns_bounded_prediction(tmp_path) -> None:
    torch.manual_seed(7)
    model = NavigationNetwork()
    weight_path = tmp_path / "navigation-v2.pt"
    torch.save(
        {
            "format_version": 1,
            "feature_count": 12,
            "state_dict": model.state_dict(),
        },
        weight_path,
    )

    predictor = TorchPolicyPredictor.from_file(weight_path)
    prediction = predictor([0.5] * 12)

    assert -1.0 <= prediction.steering <= 1.0
    assert 0.0 <= prediction.throttle <= 0.9
    assert 0.0 <= prediction.confidence <= 1.0
    assert math.isclose(
        prediction.left_score + prediction.right_score + prediction.clear_score,
        1.0,
        abs_tol=1e-6,
    )


def test_torch_policy_predictor_rejects_wrong_feature_count(tmp_path) -> None:
    model = NavigationNetwork()
    weight_path = tmp_path / "navigation-v2.pt"
    torch.save(
        {
            "format_version": 1,
            "feature_count": 12,
            "state_dict": model.state_dict(),
        },
        weight_path,
    )
    predictor = TorchPolicyPredictor.from_file(weight_path)

    with pytest.raises(ValueError, match="12 features"):
        predictor([0.5] * 11)
