from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path

import torch
from torch import Tensor, nn

from pipecheckkk_ai_v2.neural import FEATURE_COUNT, NavigationNetwork


@dataclass(frozen=True)
class TeacherTarget:
    steering: float
    throttle: float
    confidence: float
    action_index: int


def teacher_target(
    profile: list[float],
    *,
    risk: float,
    confidence: float,
    previous_steering: float,
) -> TeacherTarget:
    if len(profile) != 9:
        raise ValueError("teacher target requires a 9-sector profile")
    profile = [min(1.0, max(0.0, float(value))) for value in profile]
    left = sum(profile[:3]) / 3.0
    right = sum(profile[6:]) / 3.0

    if risk >= 0.60:
        difference = abs(right - left) / max(0.01, right + left)
        magnitude = min(1.0, 0.35 + 0.65 * difference)
        choose_right = right > left or (right == left and previous_steering >= 0.0)
        steering = magnitude if choose_right else -magnitude
        throttle = min(0.45, 0.20 + 0.25 * max(left, right))
        action_index = 1 if choose_right else 0
    else:
        positions = [-1.0 + index * 0.25 for index in range(9)]
        total = max(0.01, sum(profile))
        raw_steering = sum(position * score for position, score in zip(positions, profile, strict=True)) / total
        steering = min(1.0, max(-1.0, 0.85 * raw_steering + 0.15 * previous_steering))
        throttle = min(0.90, 0.45 + 0.45 * (sum(profile) / 9.0) * confidence)
        action_index = 2

    return TeacherTarget(
        steering=steering,
        throttle=throttle,
        confidence=min(1.0, max(0.0, confidence)),
        action_index=action_index,
    )


def build_training_dataset(
    *,
    sample_count: int,
    seed: int,
) -> tuple[Tensor, Tensor, Tensor]:
    if sample_count <= 0:
        raise ValueError("sample_count must be positive")
    rng = random.Random(seed)
    feature_rows: list[list[float]] = []
    regression_rows: list[list[float]] = []
    action_rows: list[int] = []

    for index in range(sample_count):
        obstacle = index % 2 == 0
        previous_steering = rng.uniform(-1.0, 1.0)
        confidence = rng.uniform(0.65, 1.0)
        if obstacle:
            risk = rng.uniform(0.60, 1.0)
            profile = [rng.uniform(0.05, 0.65) for _ in range(9)]
            profile[3:6] = [rng.uniform(0.01, 0.25) for _ in range(3)]
            if rng.random() < 0.5:
                profile[:3] = [rng.uniform(0.55, 1.0) for _ in range(3)]
                profile[6:] = [rng.uniform(0.05, 0.50) for _ in range(3)]
            else:
                profile[:3] = [rng.uniform(0.05, 0.50) for _ in range(3)]
                profile[6:] = [rng.uniform(0.55, 1.0) for _ in range(3)]
        else:
            risk = rng.uniform(0.0, 0.59)
            profile = [rng.uniform(0.50, 1.0) for _ in range(9)]

        target = teacher_target(
            profile,
            risk=risk,
            confidence=confidence,
            previous_steering=previous_steering,
        )
        feature_rows.append([*profile, risk, confidence, previous_steering])
        regression_rows.append([target.steering, target.throttle, target.confidence])
        action_rows.append(target.action_index)

    return (
        torch.tensor(feature_rows, dtype=torch.float32),
        torch.tensor(regression_rows, dtype=torch.float32),
        torch.tensor(action_rows, dtype=torch.int64),
    )


def train_navigation_model(
    *,
    output_path: str | Path,
    sample_count: int = 24_000,
    epochs: int = 80,
    seed: int = 42,
) -> dict[str, float]:
    torch.manual_seed(seed)
    features, regression, actions = build_training_dataset(
        sample_count=sample_count,
        seed=seed,
    )
    split = max(1, int(sample_count * 0.8))
    train_x, valid_x = features[:split], features[split:]
    train_y, valid_y = regression[:split], regression[split:]
    train_actions, valid_actions = actions[:split], actions[split:]

    model = NavigationNetwork(feature_count=FEATURE_COUNT)
    optimizer = torch.optim.Adam(model.parameters(), lr=2e-3)
    batch_size = min(512, len(train_x))
    model.train()
    for _ in range(epochs):
        order = torch.randperm(len(train_x))
        for start in range(0, len(train_x), batch_size):
            indices = order[start : start + batch_size]
            raw = model(train_x[indices])
            prediction = torch.stack(
                (
                    torch.tanh(raw[:, 0]),
                    torch.sigmoid(raw[:, 1]) * 0.90,
                    torch.sigmoid(raw[:, 2]),
                ),
                dim=1,
            )
            regression_loss = nn.functional.mse_loss(prediction, train_y[indices])
            action_loss = nn.functional.cross_entropy(raw[:, 3:6], train_actions[indices])
            loss = regression_loss * 2.0 + action_loss
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()

    model.eval()
    with torch.inference_mode():
        evaluation_x = valid_x if len(valid_x) else train_x
        evaluation_y = valid_y if len(valid_y) else train_y
        evaluation_actions = valid_actions if len(valid_actions) else train_actions
        raw = model(evaluation_x)
        steering = torch.tanh(raw[:, 0])
        throttle = torch.sigmoid(raw[:, 1]) * 0.90
        predicted_actions = raw[:, 3:6].argmax(dim=1)
        metrics = {
            "action_accuracy": float(
                (predicted_actions == evaluation_actions).float().mean().item()
            ),
            "steering_mae": float((steering - evaluation_y[:, 0]).abs().mean().item()),
            "throttle_mae": float((throttle - evaluation_y[:, 1]).abs().mean().item()),
        }

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "format_version": 1,
            "feature_count": FEATURE_COUNT,
            "state_dict": model.state_dict(),
            "metrics": metrics,
            "training": {
                "sample_count": sample_count,
                "epochs": epochs,
                "seed": seed,
                "actions": ["AVOID_LEFT", "AVOID_RIGHT", "FOLLOW"],
                "obstacle_crossing": False,
            },
        },
        destination,
    )
    return metrics
