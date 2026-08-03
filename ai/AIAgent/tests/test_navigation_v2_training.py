from __future__ import annotations

import torch

from pipecheckkk_ai_v2.training import (
    build_training_dataset,
    teacher_target,
    train_navigation_model,
)


def test_obstacle_teacher_target_is_always_left_or_right_avoidance() -> None:
    right_open = [0.1, 0.2, 0.2, 0.05, 0.1, 0.1, 0.7, 0.8, 0.9]
    left_open = list(reversed(right_open))

    right = teacher_target(right_open, risk=0.9, confidence=0.9, previous_steering=0.0)
    left = teacher_target(left_open, risk=0.9, confidence=0.9, previous_steering=0.0)

    assert right.action_index == 1
    assert right.steering >= 0.35
    assert right.throttle <= 0.45
    assert left.action_index == 0
    assert left.steering <= -0.35
    assert left.throttle <= 0.45


def test_clear_teacher_target_uses_follow_action() -> None:
    target = teacher_target([0.8] * 9, risk=0.1, confidence=0.9, previous_steering=0.0)

    assert target.action_index == 2
    assert abs(target.steering) < 0.05
    assert target.throttle > 0.45


def test_generated_dataset_has_expected_tensor_shapes() -> None:
    features, regression, actions = build_training_dataset(sample_count=32, seed=11)

    assert features.shape == (32, 12)
    assert regression.shape == (32, 3)
    assert actions.shape == (32,)
    assert features.dtype is torch.float32
    assert actions.dtype is torch.int64


def test_training_writes_loadable_versioned_weight(tmp_path) -> None:
    weight_path = tmp_path / "navigation-v2.pt"

    metrics = train_navigation_model(
        output_path=weight_path,
        sample_count=128,
        epochs=2,
        seed=5,
    )

    payload = torch.load(weight_path, map_location="cpu", weights_only=True)
    assert payload["format_version"] == 1
    assert payload["feature_count"] == 12
    assert "state_dict" in payload
    assert 0.0 <= metrics["action_accuracy"] <= 1.0
