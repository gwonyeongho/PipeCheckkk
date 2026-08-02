from __future__ import annotations

import pytest

from pipecheckkk_ai.models import LocalPlan, PerceptionResult
from pipecheckkk_ai_v2.policy import NavigationPolicyV2, PolicyPrediction
from pipecheckkk_ai_v2.router import NavigationRouter, NavigationVersion


def perception(
    profile: list[float],
    *,
    risk: float = 0.8,
    safe_for_control: bool = True,
) -> PerceptionResult:
    return PerceptionResult(
        model_name="depth+yolo",
        backend="depth-freespace",
        center_error=0.0,
        confidence=0.9,
        latency_ms=10.0,
        image_width=640,
        image_height=480,
        safe_for_control=safe_for_control,
        path_blocked_probability=risk,
        left_free_score=sum(profile[:3]) / 3,
        center_free_score=sum(profile[3:6]) / 3,
        right_free_score=sum(profile[6:]) / 3,
        free_space_profile=profile,
        note="test",
    )


class RecordingPredictor:
    def __init__(self, prediction: PolicyPrediction) -> None:
        self.prediction = prediction
        self.features: list[float] | None = None

    def __call__(self, features: list[float]) -> PolicyPrediction:
        self.features = features
        return self.prediction


def test_v2_policy_uses_neural_prediction_for_right_avoidance() -> None:
    predictor = RecordingPredictor(
        PolicyPrediction(
            steering=0.82,
            throttle=0.38,
            confidence=0.91,
            left_score=0.12,
            right_score=0.88,
            clear_score=0.0,
        )
    )
    policy = NavigationPolicyV2(predictor=predictor, model_name="test-neural-policy")
    profile = [0.1, 0.1, 0.2, 0.05, 0.05, 0.1, 0.7, 0.8, 0.9]

    plan = policy.plan(perception(profile), ultrasonic_distance_m=None)

    assert plan.action == "AI_NAVIGATION_V2_AVOID_RIGHT"
    assert plan.steering == pytest.approx(0.82)
    assert plan.throttle == pytest.approx(0.38)
    assert plan.selected_sector == 7
    assert "V2 Neural Policy" in plan.reason
    assert predictor.features == pytest.approx([*profile, 0.8, 0.9, 0.0])


def test_v2_obstacle_can_never_select_forward_or_crossing() -> None:
    predictor = RecordingPredictor(
        PolicyPrediction(
            steering=0.02,
            throttle=0.8,
            confidence=0.85,
            left_score=0.2,
            right_score=0.3,
            clear_score=0.99,
        )
    )
    policy = NavigationPolicyV2(predictor=predictor, obstacle_threshold=0.60)

    plan = policy.plan(perception([0.2] * 9, risk=0.95), ultrasonic_distance_m=None)

    assert plan.action == "AI_NAVIGATION_V2_AVOID_RIGHT"
    assert plan.steering >= 0.35
    assert plan.throttle <= 0.45
    assert "CROSS" not in plan.action


def test_v2_ultrasonic_contact_stops_before_crossing_even_when_vision_is_clear() -> None:
    predictor = RecordingPredictor(
        PolicyPrediction(
            steering=0.05,
            throttle=0.8,
            confidence=0.9,
            left_score=0.2,
            right_score=0.7,
            clear_score=0.99,
        )
    )
    policy = NavigationPolicyV2(predictor=predictor)

    plan = policy.plan(
        perception([0.8] * 9, risk=0.10),
        ultrasonic_distance_m=0.05,
    )

    assert plan.action == "STOP"
    assert plan.steering == 0.0
    assert plan.throttle == 0.0
    assert plan.risk == 1.0
    assert predictor.features is None
    assert "접촉" in plan.reason


def test_v2_rejects_perception_that_is_not_safe_for_control() -> None:
    predictor = RecordingPredictor(
        PolicyPrediction(
            steering=0.0,
            throttle=0.9,
            confidence=0.9,
            left_score=0.2,
            right_score=0.2,
            clear_score=0.9,
        )
    )
    policy = NavigationPolicyV2(predictor=predictor)

    plan = policy.plan(
        perception([0.8] * 9, risk=0.1, safe_for_control=False),
        ultrasonic_distance_m=None,
    )

    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert predictor.features is None


def test_v2_rejects_low_confidence_neural_prediction() -> None:
    predictor = RecordingPredictor(
        PolicyPrediction(
            steering=0.7,
            throttle=0.8,
            confidence=0.0,
            left_score=0.1,
            right_score=0.9,
            clear_score=0.0,
        )
    )
    policy = NavigationPolicyV2(predictor=predictor)

    plan = policy.plan(perception([0.2] * 9, risk=0.9), ultrasonic_distance_m=None)

    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert "신뢰도" in plan.reason


def test_v2_rejects_non_finite_neural_prediction() -> None:
    predictor = RecordingPredictor(
        PolicyPrediction(
            steering=float("nan"),
            throttle=0.4,
            confidence=0.9,
            left_score=0.5,
            right_score=0.5,
            clear_score=0.0,
        )
    )
    policy = NavigationPolicyV2(predictor=predictor)

    plan = policy.plan(perception([0.2] * 9, risk=0.9), ultrasonic_distance_m=None)

    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert "유효하지" in plan.reason


def test_v2_policy_carries_previous_steering_into_next_prediction() -> None:
    predictions = iter(
        [
            PolicyPrediction(
                steering=-0.6,
                throttle=0.4,
                confidence=0.8,
                left_score=0.8,
                right_score=0.2,
                clear_score=0.0,
            ),
            PolicyPrediction(
                steering=0.2,
                throttle=0.5,
                confidence=0.7,
                left_score=0.2,
                right_score=0.8,
                clear_score=0.0,
            ),
        ]
    )
    recorded: list[list[float]] = []

    def predictor(features: list[float]) -> PolicyPrediction:
        recorded.append(features)
        return next(predictions)

    policy = NavigationPolicyV2(predictor=predictor)
    scene = perception([0.7] * 9, risk=0.2)

    policy.plan(scene, ultrasonic_distance_m=None)
    policy.plan(scene, ultrasonic_distance_m=None)

    assert recorded[0][-1] == 0.0
    assert recorded[1][-1] == pytest.approx(-0.6)


def test_navigation_router_switches_between_v1_and_v2() -> None:
    class Planner:
        def __init__(self, marker: float) -> None:
            self.marker = marker
            self.reset_count = 0

        def reset(self) -> None:
            self.reset_count += 1

        def plan(self, _perception, *, ultrasonic_distance_m):
            return LocalPlan(
                steering=self.marker,
                throttle=0.4,
                risk=0.2,
                confidence=0.9,
                selected_sector=4,
                candidate_scores=[0.5] * 9,
                smoothed_free_space=[0.5] * 9,
                reason="planner",
            )

    v1 = Planner(-0.1)
    v2 = Planner(0.7)
    router = NavigationRouter(v1=v1, v2=v2, initial=NavigationVersion.V1)
    scene = perception([0.7] * 9, risk=0.2)

    assert router.plan(scene, ultrasonic_distance_m=None).steering == -0.1
    status = router.select(NavigationVersion.V2)
    assert status.active_version is NavigationVersion.V2
    assert router.plan(scene, ultrasonic_distance_m=None).steering == 0.7
    assert v1.reset_count == 1
    assert v2.reset_count == 1


def test_router_rejects_v2_when_model_is_unavailable() -> None:
    router = NavigationRouter(v1=object(), v2=None, initial=NavigationVersion.V1)

    with pytest.raises(RuntimeError, match="unavailable"):
        router.select(NavigationVersion.V2)
