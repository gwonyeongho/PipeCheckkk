from __future__ import annotations

import pytest

from pipecheckkk_ai.models import PerceptionResult
from pipecheckkk_ai_v2.router import NavigationRouter, NavigationVersion
from pipecheckkk_ai_v4.adapter import ReferenceDetourPlannerV4
from pipecheckkk_ai_v4.policy import (
    DetourPhaseV4,
    ReferenceDetourPolicyV4,
    ScanResultV4,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def scan(
    *,
    left: float = 0.7,
    center: float = 0.9,
    right: float = 0.7,
    valid: bool = True,
    obstacle_ahead: bool = False,
    confidence: float = 0.9,
    histogram: tuple[float, ...] = (),
) -> ScanResultV4:
    return ScanResultV4(
        left_free_score=left,
        center_free_score=center,
        right_free_score=right,
        valid=valid,
        obstacle_ahead=obstacle_ahead,
        confidence=confidence,
        histogram=histogram,
    )


def perception(
    *,
    left: float = 0.7,
    center: float = 0.9,
    right: float = 0.7,
    safe_for_control: bool = True,
    blocked: float = 0.1,
    confidence: float = 0.9,
    top_label: str | None = None,
    profile: list[float] | None = None,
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
        path_blocked_probability=blocked,
        left_free_score=left,
        center_free_score=center,
        right_free_score=right,
        free_space_profile=(
            profile if profile is not None else [left] * 3 + [center] * 3 + [right] * 3
        ),
        top_label=top_label,
        note="v4 adapter boundary test",
    )


def run_detour(
    policy: ReferenceDetourPolicyV4,
    clock: FakeClock,
    *,
    steps: int,
    distance_m: float,
    step_s: float = 0.10,
    **scan_kwargs: object,
) -> list[str]:
    actions: list[str] = []
    for _ in range(steps):
        clock.advance(step_s)
        plan = policy.plan(scan(**scan_kwargs), ultrasonic_distance_m=distance_m)
        actions.append(plan.action)
    return actions


def test_v4_cruises_straight_while_the_front_range_is_clear() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)

    plan = policy.plan(scan(), ultrasonic_distance_m=0.80)

    assert plan.action == "AI_NAVIGATION_V4_CRUISE_FORWARD"
    assert plan.steering == pytest.approx(0.0)
    assert plan.throttle == pytest.approx(0.40)
    assert policy.phase is DetourPhaseV4.CRUISE


def test_v4_scans_both_sides_and_commits_to_the_widest_histogram_gap() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)

    plan = policy.plan(
        scan(histogram=(0.1, 0.1, 0.1, 0.2, 0.2, 0.2, 0.9, 0.9, 0.9)),
        ultrasonic_distance_m=0.25,
    )

    assert plan.action == "AI_NAVIGATION_V4_DETOUR_TURN_RIGHT"
    assert plan.steering > 0.0
    assert policy.phase is DetourPhaseV4.TURN_OUT
    assert "스캔" in plan.reason


def test_v4_keeps_the_committed_side_when_turning_flips_the_camera_scores() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)

    first = policy.plan(
        scan(left=0.90, center=0.20, right=0.30, obstacle_ahead=True),
        ultrasonic_distance_m=0.25,
    )
    clock.advance(0.10)
    rotated_view = policy.plan(
        scan(left=0.10, center=0.20, right=0.95, obstacle_ahead=True),
        ultrasonic_distance_m=0.25,
    )

    assert first.action == "AI_NAVIGATION_V4_DETOUR_TURN_LEFT"
    assert rotated_view.action == "AI_NAVIGATION_V4_DETOUR_TURN_LEFT"
    assert rotated_view.steering < 0.0


def test_v4_turn_out_leg_ends_on_measured_heading_not_on_a_fixed_delay() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)
    policy.plan(scan(left=0.9, right=0.2), ultrasonic_distance_m=0.25)

    # 0.85 steering * 1.20 rad/s needs ~0.60s to reach the 0.61 rad target.
    run_detour(policy, clock, steps=5, distance_m=0.60, step_s=0.10)
    assert policy.phase is DetourPhaseV4.TURN_OUT

    run_detour(policy, clock, steps=1, distance_m=0.60, step_s=0.10)
    assert policy.phase is DetourPhaseV4.PASS
    assert policy.odometry.heading_rad == pytest.approx(-0.612, abs=1e-3)


def test_v4_pass_leg_ends_on_virtual_encoder_lateral_clearance() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)
    policy.plan(scan(left=0.9, right=0.2), ultrasonic_distance_m=0.25)
    run_detour(policy, clock, steps=6, distance_m=0.60)
    assert policy.phase is DetourPhaseV4.PASS

    while policy.phase is DetourPhaseV4.PASS:
        clock.advance(0.10)
        plan = policy.plan(scan(), ultrasonic_distance_m=0.60)

    assert plan.action == "AI_NAVIGATION_V4_DETOUR_PASS"
    assert abs(policy.odometry.lateral_m) >= policy.lateral_clearance_m
    assert policy.phase is DetourPhaseV4.TURN_IN


def test_v4_full_detour_returns_to_the_original_heading_and_lateral_offset() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)
    policy.plan(scan(left=0.9, right=0.2), ultrasonic_distance_m=0.25)

    seen: list[DetourPhaseV4] = []
    cancelled_heading_rad = None
    cancelled_lateral_m = None
    for _ in range(400):
        clock.advance(0.10)
        plan = policy.plan(scan(), ultrasonic_distance_m=0.60)
        if not seen or seen[-1] is not policy.phase:
            seen.append(policy.phase)
            if policy.phase is DetourPhaseV4.REJOIN:
                cancelled_heading_rad = policy.odometry.heading_rad
                cancelled_lateral_m = policy.odometry.lateral_m
        if plan.action == "AI_NAVIGATION_V4_PATH_REJOINED":
            break

    assert plan.action == "AI_NAVIGATION_V4_PATH_REJOINED"
    # Bug1 leave point: the detour must undo exactly what it introduced before
    # the rejoin check starts, not merely run out its timers.
    assert cancelled_heading_rad is not None
    assert abs(cancelled_heading_rad) <= policy.heading_tolerance_rad
    assert cancelled_lateral_m is not None
    assert abs(cancelled_lateral_m) <= 0.05
    assert seen == [
        DetourPhaseV4.TURN_OUT,
        DetourPhaseV4.PASS,
        DetourPhaseV4.TURN_IN,
        DetourPhaseV4.CLOSE,
        DetourPhaseV4.STRAIGHTEN,
        DetourPhaseV4.REJOIN,
        DetourPhaseV4.CRUISE,
    ]
    assert policy.phase is DetourPhaseV4.CRUISE
    assert policy.odometry.heading_rad == pytest.approx(0.0)
    assert policy.odometry.lateral_m == pytest.approx(0.0)


def test_v4_does_not_steer_back_toward_the_path_while_the_obstacle_is_still_there() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)
    policy.plan(scan(left=0.9, right=0.2), ultrasonic_distance_m=0.25)
    run_detour(policy, clock, steps=6, distance_m=0.60)
    assert policy.phase is DetourPhaseV4.PASS

    clock.advance(0.10)
    plan = policy.plan(scan(obstacle_ahead=True), ultrasonic_distance_m=0.20)

    assert plan.action == "AI_NAVIGATION_V4_DETOUR_TURN_LEFT"
    assert plan.steering < 0.0
    assert policy.phase is DetourPhaseV4.TURN_OUT
    assert "복귀를 미루고" in plan.reason


def test_v4_rejoin_needs_three_consecutive_reacquired_frames() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)
    policy.plan(scan(left=0.9, right=0.2), ultrasonic_distance_m=0.25)
    while policy.phase is not DetourPhaseV4.REJOIN:
        clock.advance(0.10)
        policy.plan(scan(), ultrasonic_distance_m=0.60)

    clock.advance(0.10)
    first = policy.plan(scan(center=0.90), ultrasonic_distance_m=0.60)
    clock.advance(0.10)
    lost = policy.plan(scan(center=0.20), ultrasonic_distance_m=0.60)
    clock.advance(0.10)
    again = policy.plan(scan(center=0.90), ultrasonic_distance_m=0.60)
    clock.advance(0.10)
    second = policy.plan(scan(center=0.90), ultrasonic_distance_m=0.60)
    clock.advance(0.10)
    third = policy.plan(scan(center=0.90), ultrasonic_distance_m=0.60)

    assert first.action == "AI_NAVIGATION_V4_REJOIN_FORWARD"
    assert "1/3" in first.reason
    assert lost.action == "AI_NAVIGATION_V4_REJOIN_FORWARD"
    assert "0/3" in lost.reason
    assert again.action == "AI_NAVIGATION_V4_REJOIN_FORWARD"
    assert second.action == "AI_NAVIGATION_V4_REJOIN_FORWARD"
    assert third.action == "AI_NAVIGATION_V4_PATH_REJOINED"


def test_v4_uses_hysteresis_so_a_marginal_range_does_not_flap_the_detour() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)

    cruising = policy.plan(scan(), ultrasonic_distance_m=0.31)
    clock.advance(0.10)
    triggered = policy.plan(scan(left=0.9, right=0.2), ultrasonic_distance_m=0.29)
    run_detour(policy, clock, steps=6, distance_m=0.35)
    clock.advance(0.10)
    marginal = policy.plan(scan(), ultrasonic_distance_m=0.35)

    assert cruising.action == "AI_NAVIGATION_V4_CRUISE_FORWARD"
    assert triggered.action == "AI_NAVIGATION_V4_DETOUR_TURN_LEFT"
    assert marginal.action == "AI_NAVIGATION_V4_DETOUR_PASS"
    assert policy.phase is DetourPhaseV4.PASS


def test_v4_stops_when_the_detour_cannot_find_an_opening() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)
    policy.plan(scan(left=0.9, right=0.2, obstacle_ahead=True), ultrasonic_distance_m=0.10)

    plan = None
    for _ in range(200):
        clock.advance(0.10)
        plan = policy.plan(
            scan(left=0.9, right=0.2, obstacle_ahead=True),
            ultrasonic_distance_m=0.10,
        )
        if plan.action == "STOP":
            break

    assert plan is not None
    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert "우회로가 없다" in plan.reason


def test_v4_stops_on_contact_range() -> None:
    plan = ReferenceDetourPolicyV4().plan(scan(), ultrasonic_distance_m=0.02)

    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert "접촉" in plan.reason


@pytest.mark.parametrize("distance_m", [None, float("nan"), float("inf"), -0.1])
def test_v4_stops_without_a_usable_range_reading(distance_m: float | None) -> None:
    plan = ReferenceDetourPolicyV4().plan(scan(), ultrasonic_distance_m=distance_m)

    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert "초음파" in plan.reason


def test_v4_stops_when_the_camera_scan_is_invalid() -> None:
    plan = ReferenceDetourPolicyV4().plan(scan(valid=False), ultrasonic_distance_m=0.80)

    assert plan.action == "STOP"
    assert plan.throttle == 0.0
    assert "카메라" in plan.reason


def test_v4_reset_clears_the_leave_point_bookkeeping() -> None:
    clock = FakeClock()
    policy = ReferenceDetourPolicyV4(monotonic_clock=clock)
    policy.plan(scan(left=0.9, right=0.2), ultrasonic_distance_m=0.25)
    run_detour(policy, clock, steps=6, distance_m=0.60)

    policy.reset()

    assert policy.phase is DetourPhaseV4.CRUISE
    assert policy.odometry.heading_rad == pytest.approx(0.0)
    assert policy.odometry.lateral_m == pytest.approx(0.0)


def test_v4_adapter_passes_the_nine_bin_histogram_through_to_the_scan() -> None:
    planner = ReferenceDetourPlannerV4()

    plan = planner.plan(
        perception(profile=[0.05] * 3 + [0.10] * 3 + [0.95] * 3),
        ultrasonic_distance_m=0.25,
    )

    assert plan.action == "AI_NAVIGATION_V4_DETOUR_TURN_RIGHT"
    assert plan.candidate_scores == [0.05] * 3 + [0.10] * 3 + [0.95] * 3


def test_v4_adapter_treats_a_high_blocked_probability_as_an_obstacle() -> None:
    clock = FakeClock()
    planner = ReferenceDetourPlannerV4(ReferenceDetourPolicyV4(monotonic_clock=clock))
    planner.plan(perception(left=0.9, right=0.2, blocked=0.90), ultrasonic_distance_m=0.25)
    for _ in range(6):
        clock.advance(0.10)
        planner.plan(perception(blocked=0.90), ultrasonic_distance_m=0.60)
    assert planner.phase is DetourPhaseV4.PASS

    clock.advance(0.10)
    plan = planner.plan(perception(blocked=0.90), ultrasonic_distance_m=0.60)

    # The obstacle is still reported, so the pass leg may not hand over to the
    # return legs even though the range reading is clear.
    assert plan.action == "AI_NAVIGATION_V4_DETOUR_PASS"
    assert planner.phase is DetourPhaseV4.PASS


def test_v4_router_exposes_v4_and_skips_the_v1_v2_recovery_wrapper() -> None:
    clock = FakeClock()
    router = NavigationRouter(
        v1=ReferenceDetourPlannerV4(),
        v2=None,
        v4=ReferenceDetourPlannerV4(ReferenceDetourPolicyV4(monotonic_clock=clock)),
        initial=NavigationVersion.V4,
    )

    status = router.status()
    avoid = router.plan(perception(left=0.9, right=0.2), ultrasonic_distance_m=0.25)
    clock.advance(1.0)
    following = router.plan(perception(), ultrasonic_distance_m=0.60)

    assert status.v4_available is True
    assert status.active_version is NavigationVersion.V4
    assert router.decision_model == "reference-detour-rejoin-v4"
    assert avoid.action == "AI_NAVIGATION_V4_DETOUR_TURN_LEFT"
    assert not following.action.startswith("AI_PATH_")


def test_v4_router_rejects_selection_when_the_policy_is_missing() -> None:
    router = NavigationRouter(v1=ReferenceDetourPlannerV4(), v2=None)

    assert router.status().v4_available is False
    with pytest.raises(RuntimeError):
        router.select(NavigationVersion.V4)
