from __future__ import annotations

import pytest

from pipecheckkk_ai.models import LocalPlan, PerceptionResult
from pipecheckkk_ai_v2.router import NavigationRouter, NavigationVersion


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class RiskPlanner:
    def reset(self) -> None:
        return None

    def plan(
        self,
        perception: PerceptionResult,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        del ultrasonic_distance_m
        if not perception.safe_for_control:
            return local_plan(action="STOP", steering=0.0, throttle=0.0, reason="unsafe")
        if perception.path_blocked_probability >= 0.60:
            return local_plan(
                action="AI_NAVIGATION_V2_AVOID_RIGHT",
                steering=0.8,
                throttle=0.4,
                reason="obstacle",
            )
        return local_plan(
            action="AI_NAVIGATION_V2_FORWARD",
            steering=0.0,
            throttle=0.7,
            reason="clear",
        )


class V1RiskPlanner(RiskPlanner):
    def plan(
        self,
        perception: PerceptionResult,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        del ultrasonic_distance_m
        if not perception.safe_for_control:
            return local_plan(action="STOP", steering=0.0, throttle=0.0, reason="unsafe")
        if perception.path_blocked_probability >= 0.70:
            return local_plan(
                action="AI_LOCAL_PLAN",
                steering=-1.0,
                throttle=0.45,
                reason="시야 위험도가 높아 왼쪽 강제 회피 방향을 유지합니다.",
            )
        return local_plan(action="AI_LOCAL_PLAN", steering=0.0, throttle=0.7, reason="clear")


class V3RiskPlanner(RiskPlanner):
    def plan(
        self,
        perception: PerceptionResult,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        del ultrasonic_distance_m
        if not perception.safe_for_control:
            return local_plan(action="STOP", steering=0.0, throttle=0.0, reason="unsafe")
        if perception.path_blocked_probability >= 0.60:
            return local_plan(
                action="AI_NAVIGATION_V3_AVOID_LEFT",
                steering=-0.85,
                throttle=0.30,
                reason="obstacle",
            )
        return local_plan(
            action="AI_NAVIGATION_V3_RETURN_FORWARD",
            steering=0.0,
            throttle=0.40,
            reason="clear",
        )


def local_plan(*, action: str, steering: float, throttle: float, reason: str) -> LocalPlan:
    return LocalPlan(
        action=action,
        steering=steering,
        throttle=throttle,
        risk=0.8 if "AVOID" in action else 0.1,
        confidence=0.9,
        selected_sector=7 if steering > 0 else 4,
        candidate_scores=[0.5] * 9,
        smoothed_free_space=[0.8] * 9,
        reason=reason,
    )


def scene(*, blocked: float, safe_for_control: bool = True) -> PerceptionResult:
    return PerceptionResult(
        model_name="depth+yolo",
        backend="test",
        center_error=0.0,
        confidence=0.9,
        latency_ms=1.0,
        image_width=640,
        image_height=480,
        safe_for_control=safe_for_control,
        path_blocked_probability=blocked,
        left_free_score=0.2,
        center_free_score=0.8,
        right_free_score=0.8,
        free_space_profile=[0.8] * 9,
        note="test",
    )


def test_v2_returns_planner_output_unchanged_without_shared_recovery() -> None:
    clock = FakeClock()
    planner = RiskPlanner()
    router = NavigationRouter(
        v1=planner,
        v2=planner,
        initial=NavigationVersion.V2,
        monotonic_clock=clock,
        minimum_avoidance_s=0.20,
    )

    avoid = router.plan(scene(blocked=0.90), ultrasonic_distance_m=None)
    clock.advance(0.30)
    clear = router.plan(scene(blocked=0.10), ultrasonic_distance_m=None)
    clock.advance(10.0)
    still_clear = router.plan(scene(blocked=0.10), ultrasonic_distance_m=None)

    assert avoid.action == "AI_NAVIGATION_V2_AVOID_RIGHT"
    assert clear == local_plan(
        action="AI_NAVIGATION_V2_FORWARD",
        steering=0.0,
        throttle=0.7,
        reason="clear",
    )
    assert still_clear == clear


def test_v1_clears_thirty_centimeters_recovers_path_then_latches_stop() -> None:
    clock = FakeClock()
    planner = V1RiskPlanner()
    router = NavigationRouter(
        v1=planner,
        v2=None,
        monotonic_clock=clock,
        robot_length_m=0.20,
        body_clearance_margin_m=0.10,
        minimum_avoidance_s=0.20,
    )

    avoid = router.plan(scene(blocked=0.90), ultrasonic_distance_m=None)
    clock.advance(0.30)
    clearance = router.plan(scene(blocked=0.10), ultrasonic_distance_m=None)
    clock.advance(2.99)
    still_clearing = router.plan(scene(blocked=0.10), ultrasonic_distance_m=None)
    clock.advance(0.02)
    recover = router.plan(scene(blocked=0.10), ultrasonic_distance_m=None)
    clock.advance(0.31)
    stopped = router.plan(scene(blocked=0.10), ultrasonic_distance_m=None)
    still_stopped = router.plan(scene(blocked=0.10), ultrasonic_distance_m=None)

    assert avoid.steering == pytest.approx(-1.0)
    assert clearance.action == "AI_PATH_BODY_CLEARANCE"
    assert clearance.steering == pytest.approx(0.0)
    assert clearance.throttle == pytest.approx(0.40)
    assert "0.30m" in clearance.reason
    assert "3.00초" in clearance.reason
    assert "0.10m/s" in clearance.reason
    assert still_clearing.action == "AI_PATH_BODY_CLEARANCE"
    assert recover.action == "AI_PATH_RECOVER_RIGHT"
    assert recover.steering > 0.0
    assert stopped.action == "STOP"
    assert stopped.throttle == pytest.approx(0.0)
    assert "복귀 완료" in stopped.reason
    assert still_stopped.action == "STOP"


def test_v3_clears_thirty_centimeters_recovers_path_then_latches_stop() -> None:
    clock = FakeClock()
    v3 = V3RiskPlanner()
    router = NavigationRouter(
        v1=V1RiskPlanner(),
        v2=None,
        v3=v3,
        initial=NavigationVersion.V3,
        monotonic_clock=clock,
        robot_length_m=0.20,
        body_clearance_margin_m=0.10,
        minimum_avoidance_s=0.20,
    )

    avoid = router.plan(scene(blocked=0.90), ultrasonic_distance_m=0.25)
    clock.advance(0.30)
    clearance = router.plan(scene(blocked=0.10), ultrasonic_distance_m=0.60)
    clock.advance(3.01)
    recover = router.plan(scene(blocked=0.10), ultrasonic_distance_m=0.60)
    clock.advance(0.31)
    stopped = router.plan(scene(blocked=0.10), ultrasonic_distance_m=0.60)
    still_stopped = router.plan(scene(blocked=0.90), ultrasonic_distance_m=0.20)

    assert avoid.action == "AI_NAVIGATION_V3_AVOID_LEFT"
    assert clearance.action == "AI_PATH_BODY_CLEARANCE"
    assert clearance.throttle == pytest.approx(0.40)
    assert "0.30m" in clearance.reason
    assert "3.00초" in clearance.reason
    assert "0.10m/s" in clearance.reason
    assert recover.action == "AI_PATH_RECOVER_RIGHT"
    assert recover.steering > 0.0
    assert stopped.action == "STOP"
    assert stopped.throttle == pytest.approx(0.0)
    assert "복귀 완료" in stopped.reason
    assert still_stopped.action == "STOP"


def test_counter_steer_uses_full_avoidance_duration_beyond_two_seconds() -> None:
    clock = FakeClock()
    planner = V1RiskPlanner()
    router = NavigationRouter(
        v1=planner,
        v2=None,
        monotonic_clock=clock,
        minimum_avoidance_s=0.20,
    )

    router.plan(scene(blocked=0.90), ultrasonic_distance_m=None)
    clock.advance(3.50)
    assert router.plan(scene(blocked=0.10), ultrasonic_distance_m=None).action == "AI_PATH_BODY_CLEARANCE"
    clock.advance(3.01)
    assert router.plan(scene(blocked=0.10), ultrasonic_distance_m=None).action == "AI_PATH_RECOVER_RIGHT"
    clock.advance(2.01)
    assert router.plan(scene(blocked=0.10), ultrasonic_distance_m=None).action == "AI_PATH_RECOVER_RIGHT"
    clock.advance(1.50)
    assert router.plan(scene(blocked=0.10), ultrasonic_distance_m=None).action == "STOP"
