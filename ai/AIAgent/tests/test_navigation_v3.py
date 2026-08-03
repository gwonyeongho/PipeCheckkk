from __future__ import annotations

import pytest

from pipecheckkk_ai.models import PerceptionResult
from pipecheckkk_ai_v2.router import NavigationRouter, NavigationVersion
from pipecheckkk_ai_v3.adapter import CameraUltrasonicPlannerV3
from pipecheckkk_ai_v3.policy import CameraDecisionV3, CameraUltrasonicPolicyV3


def camera(
    *,
    left: float = 0.7,
    center: float = 0.9,
    right: float = 0.7,
    valid: bool = True,
    obstacle_detected: bool = False,
    confidence: float = 0.9,
) -> CameraDecisionV3:
    scores = {"LEFT": left, "FORWARD": center, "RIGHT": right}
    return CameraDecisionV3(
        direction=max(scores, key=scores.__getitem__),
        left_free_score=left,
        center_free_score=center,
        right_free_score=right,
        valid=valid,
        obstacle_detected=obstacle_detected,
        confidence=confidence,
    )


def perception(
    *,
    left: float = 0.7,
    center: float = 0.9,
    right: float = 0.7,
    safe_for_control: bool = True,
    confidence: float = 0.9,
    top_label: str | None = None,
) -> PerceptionResult:
    return PerceptionResult(
        model_name="camera-source",
        backend="test-camera",
        center_error=right - left,
        confidence=confidence,
        latency_ms=1.0,
        image_width=640,
        image_height=480,
        safe_for_control=safe_for_control,
        path_blocked_probability=0.99,
        left_free_score=left,
        center_free_score=center,
        right_free_score=right,
        free_space_profile=[left] * 3 + [center] * 3 + [right] * 3,
        top_label=top_label,
        note="adapter boundary test",
    )


def test_v3_safe_ultrasonic_distance_uses_camera_forward_decision() -> None:
    plan = CameraUltrasonicPolicyV3().plan(camera(), ultrasonic_distance_m=0.60)

    assert plan.action == "AI_NAVIGATION_V3_CAMERA_FORWARD"
    assert plan.steering == pytest.approx(0.0)
    assert 0.0 < plan.throttle <= 0.90
    assert "카메라" in plan.reason


def test_v3_warning_distance_turns_toward_camera_free_side() -> None:
    plan = CameraUltrasonicPolicyV3().plan(
        camera(left=0.85, center=0.25, right=0.35),
        ultrasonic_distance_m=0.25,
    )

    assert plan.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert plan.steering == pytest.approx(-0.85)
    assert plan.throttle == pytest.approx(0.30)
    assert "초음파" in plan.reason


def test_v3_distance_above_contact_avoids_without_rear_sensor_stop() -> None:
    plan = CameraUltrasonicPolicyV3().plan(
        camera(left=0.9, center=0.1, right=0.2),
        ultrasonic_distance_m=0.10,
    )

    assert plan.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert plan.throttle == pytest.approx(0.30)
    assert plan.steering < 0.0
    assert "후방 센서" not in plan.reason


@pytest.mark.parametrize(
    ("left", "right", "expected_action", "steering_sign"),
    [
        (0.90, 0.25, "AI_NAVIGATION_V3_CAMERA_LEFT", -1),
        (0.25, 0.90, "AI_NAVIGATION_V3_CAMERA_RIGHT", 1),
    ],
)
def test_v3_safe_distance_uses_camera_discrete_steering(
    left: float,
    right: float,
    expected_action: str,
    steering_sign: int,
) -> None:
    plan = CameraUltrasonicPolicyV3().plan(
        camera(left=left, center=0.35, right=right),
        ultrasonic_distance_m=0.70,
    )

    assert plan.action == expected_action
    assert plan.steering * steering_sign > 0
    assert plan.throttle == pytest.approx(0.35)


def test_v3_equal_camera_scores_prefer_forward_instead_of_left_bias() -> None:
    planner = CameraUltrasonicPlannerV3()

    plan = planner.plan(
        perception(left=0.2648, center=0.2648, right=0.2648),
        ultrasonic_distance_m=0.48,
    )

    assert plan.action == "AI_NAVIGATION_V3_CAMERA_FORWARD"
    assert plan.steering == 0.0


def test_v3_locks_avoidance_direction_when_turning_changes_camera_scores() -> None:
    policy = CameraUltrasonicPolicyV3()
    first = policy.plan(
        camera(left=0.90, center=0.20, right=0.30, obstacle_detected=True),
        ultrasonic_distance_m=0.25,
    )
    rotated_view = policy.plan(
        camera(left=0.10, center=0.20, right=0.95, obstacle_detected=True),
        ultrasonic_distance_m=0.25,
    )

    assert first.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert rotated_view.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert rotated_view.steering < 0.0


def test_v3_filters_ultrasonic_with_reference_weighted_average() -> None:
    policy = CameraUltrasonicPolicyV3()
    policy.plan(camera(), ultrasonic_distance_m=0.40)

    plan = policy.plan(
        camera(left=0.85, center=0.2, right=0.3),
        ultrasonic_distance_m=0.20,
    )

    assert plan.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert "24.0cm" in plan.reason


def test_v3_raw_close_sample_avoids_instead_of_triggering_emergency_stop() -> None:
    policy = CameraUltrasonicPolicyV3()
    policy.plan(camera(), ultrasonic_distance_m=0.60)

    plan = policy.plan(camera(left=0.9, center=0.2, right=0.1), ultrasonic_distance_m=0.10)

    assert plan.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert plan.throttle == pytest.approx(0.30)


def test_v3_stops_when_camera_contract_is_invalid() -> None:
    plan = CameraUltrasonicPolicyV3().plan(
        camera(valid=False),
        ultrasonic_distance_m=0.80,
    )

    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert "카메라" in plan.reason


def test_v3_does_not_reuse_v2_confidence_threshold() -> None:
    plan = CameraUltrasonicPolicyV3().plan(
        camera(confidence=0.01, valid=True),
        ultrasonic_distance_m=0.80,
    )

    assert plan.action == "AI_NAVIGATION_V3_CAMERA_FORWARD"
    assert plan.throttle == pytest.approx(0.40)


@pytest.mark.parametrize("distance_m", [float("nan"), float("inf"), -0.1])
def test_v3_stops_on_invalid_ultrasonic_value(distance_m: float) -> None:
    plan = CameraUltrasonicPolicyV3().plan(camera(), ultrasonic_distance_m=distance_m)

    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert "초음파" in plan.reason


def test_v3_returns_to_original_straight_path_after_obstacle_disappears() -> None:
    policy = CameraUltrasonicPolicyV3()
    avoiding = policy.plan(
        camera(left=0.90, center=0.20, right=0.30, obstacle_detected=True),
        ultrasonic_distance_m=0.25,
    )

    returned = policy.plan(
        camera(left=0.30, center=0.90, right=0.30, obstacle_detected=False),
        ultrasonic_distance_m=0.40,
    )

    assert avoiding.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert returned.action == "AI_NAVIGATION_V3_RETURN_FORWARD"
    assert returned.steering == 0.0
    assert returned.throttle == pytest.approx(0.40)
    assert "직선 경로" in returned.reason


def test_v3_front_mounted_sensor_zero_means_physical_contact() -> None:
    plan = CameraUltrasonicPolicyV3().plan(camera(), ultrasonic_distance_m=0.0)

    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert "접촉" in plan.reason


def test_v3_contact_stops_once_then_reverses_slowly_for_two_seconds() -> None:
    clock = [0.0]
    policy = CameraUltrasonicPolicyV3(monotonic_clock=lambda: clock[0])

    contact = policy.plan(camera(), ultrasonic_distance_m=0.02)
    reversing = policy.plan(camera(), ultrasonic_distance_m=0.02)
    clock[0] = 1.99
    still_reversing = policy.plan(camera(), ultrasonic_distance_m=0.10)
    clock[0] = 2.0
    completed = policy.plan(camera(), ultrasonic_distance_m=0.20)
    resumed_avoidance = policy.plan(
        camera(left=0.9, center=0.2, right=0.1, obstacle_detected=True),
        ultrasonic_distance_m=0.20,
    )

    assert contact.action == "STOP"
    assert reversing.action == "AI_NAVIGATION_V3_BACKWARD"
    assert reversing.steering == 0.0
    assert reversing.throttle == pytest.approx(0.20)
    assert still_reversing.action == "AI_NAVIGATION_V3_BACKWARD"
    assert completed.action == "STOP"
    assert "2초" in completed.reason
    assert resumed_avoidance.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert resumed_avoidance.throttle == pytest.approx(0.30)


@pytest.mark.parametrize(
    ("distance_m", "expected_action"),
    [
        (0.021, "AI_NAVIGATION_V3_AVOID_LEFT"),
        (0.149, "AI_NAVIGATION_V3_AVOID_LEFT"),
        (0.150, "AI_NAVIGATION_V3_AVOID_LEFT"),
        (0.299, "AI_NAVIGATION_V3_AVOID_LEFT"),
        (0.300, "AI_NAVIGATION_V3_CAMERA_LEFT"),
    ],
)
def test_v3_uses_2_and_30cm_boundaries(
    distance_m: float,
    expected_action: str,
) -> None:
    plan = CameraUltrasonicPolicyV3().plan(
        camera(left=0.9, center=0.8, right=0.2),
        ultrasonic_distance_m=distance_m,
    )

    assert plan.action == expected_action


def test_v3_front_mounted_sensor_uses_raw_distance_without_chassis_offset() -> None:
    policy = CameraUltrasonicPolicyV3()

    danger = policy.plan(camera(), ultrasonic_distance_m=0.149)
    policy.reset()
    warning = policy.plan(camera(left=0.9, right=0.2), ultrasonic_distance_m=0.15)

    assert danger.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert warning.action == "AI_NAVIGATION_V3_AVOID_LEFT"


def test_v3_camera_adapter_only_translates_direction_and_validity() -> None:
    planner = CameraUltrasonicPlannerV3()

    plan = planner.plan(
        perception(left=0.20, center=0.10, right=0.95, confidence=0.01),
        ultrasonic_distance_m=0.70,
    )

    assert plan.action == "AI_NAVIGATION_V3_CAMERA_RIGHT"
    assert plan.steering > 0


def test_v3_does_not_return_forward_while_camera_still_sees_obstacle() -> None:
    planner = CameraUltrasonicPlannerV3()
    planner.plan(
        perception(left=0.90, center=0.20, right=0.30, top_label="obstacle"),
        ultrasonic_distance_m=0.25,
    )

    plan = planner.plan(
        perception(left=0.30, center=0.90, right=0.30, top_label="obstacle"),
        ultrasonic_distance_m=None,
    )

    assert plan.action == "STOP"
    assert plan.throttle == 0.0


def test_v3_router_applies_thirty_centimeter_body_clearance_before_recovery() -> None:
    clock = [0.0]
    v3 = CameraUltrasonicPlannerV3()
    router = NavigationRouter(
        v1=CameraUltrasonicPlannerV3(),
        v2=None,
        v3=v3,
        initial=NavigationVersion.V3,
        monotonic_clock=lambda: clock[0],
    )

    avoid = router.plan(
        perception(left=0.9, center=0.2, right=0.3),
        ultrasonic_distance_m=0.25,
    )
    clock[0] = 1.0
    clear = router.plan(perception(), ultrasonic_distance_m=0.60)

    assert avoid.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert clear.action == "AI_PATH_BODY_CLEARANCE"
    assert clear.steering == 0.0
    assert "0.30m" in clear.reason
