import pytest

from pipecheckkk_ai.control import DriveController
from pipecheckkk_ai.models import (
    AgentDecision,
    AutonomyAction,
    DriveObservation,
    LocalPlan,
    MissionState,
)


def test_default_real_drive_profile_matches_keyboard_ninety_percent_cruise() -> None:
    controller = DriveController()

    centered = controller.compute(
        DriveObservation(
            center_error=0.0,
            perception_confidence=0.95,
            frame_age_s=0.1,
            ultrasonic_distance_m=1.0,
        ),
        dt_s=0.1,
    )
    hard_curve = controller.compute(
        DriveObservation(
            center_error=1.0,
            perception_confidence=0.95,
            frame_age_s=0.1,
            ultrasonic_distance_m=1.0,
        ),
        dt_s=0.1,
    )

    assert centered.left_speed == pytest.approx(0.90)
    assert centered.right_speed == pytest.approx(0.90)
    assert hard_curve.left_speed <= 0.90
    assert hard_curve.right_speed <= 0.90


def test_obstacle_bypass_is_a_bounded_low_speed_straight_command() -> None:
    controller = DriveController(bypass_speed=0.45)
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.85,
        frame_age_s=0.0,
        ultrasonic_distance_m=0.60,
        perception_model="depth-freespace",
    )
    decision = AgentDecision(
        action=AutonomyAction.BYPASS_OBSTACLE,
        reason="장애물 옆 통과",
        mission_state=MissionState.RUNNING,
    )

    command = controller.compute_decision(observation, decision, dt_s=0.1)

    assert command.action == "BYPASS_OBSTACLE"
    assert command.left_speed == pytest.approx(0.45)
    assert command.right_speed == pytest.approx(0.45)
    assert command.safety_approved is True


def test_ai_local_plan_becomes_continuous_bounded_differential_drive() -> None:
    controller = DriveController(max_speed=0.90)
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.9,
        frame_age_s=0.0,
        ultrasonic_distance_m=0.50,
        perception_model="depth-freespace",
    )
    plan = LocalPlan(
        steering=0.50,
        throttle=0.40,
        risk=0.70,
        confidence=0.90,
        selected_sector=7,
        candidate_scores=[0.1] * 9,
        smoothed_free_space=[0.2] * 9,
        reason="우측 자유공간 후보가 가장 안전합니다.",
    )

    command = controller.compute_local_plan(observation, plan)

    assert command.action == "AI_LOCAL_PLAN"
    assert command.left_speed == pytest.approx(0.60)
    assert command.right_speed == pytest.approx(0.20)
    assert command.safety_approved is True


def test_v3_backward_plan_becomes_a_low_speed_backward_command() -> None:
    controller = DriveController(max_speed=0.90)
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.9,
        frame_age_s=0.0,
        ultrasonic_distance_m=0.02,
        perception_model="depth-freespace",
    )
    plan = LocalPlan(
        action="AI_NAVIGATION_V3_BACKWARD",
        steering=0.0,
        throttle=0.20,
        risk=1.0,
        confidence=0.9,
        selected_sector=4,
        candidate_scores=[0.2] * 9,
        smoothed_free_space=[0.2] * 9,
        reason="접촉 회피 저속 후진",
    )

    command = controller.compute_local_plan(observation, plan)

    assert command.action == "BACKWARD"
    assert command.left_speed == pytest.approx(0.20)
    assert command.right_speed == pytest.approx(0.20)
    assert command.safety_approved is True


def test_ai_local_plan_carries_active_navigation_model_into_drive_command() -> None:
    controller = DriveController(max_speed=0.90)
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.9,
        frame_age_s=0.0,
        ultrasonic_distance_m=0.50,
        perception_model="depth-freespace",
    )
    plan = LocalPlan(
        action="AI_NAVIGATION_V2_AVOID_RIGHT",
        steering=0.6,
        throttle=0.4,
        risk=0.8,
        confidence=0.9,
        selected_sector=7,
        candidate_scores=[0.2] * 9,
        smoothed_free_space=[0.2] * 9,
        reason="V2 우측 회피",
    )

    command = controller.compute_local_plan(
        observation,
        plan,
        decision_model="pipecheckkk-ai-v2-neural-policy",
    )

    assert command.decision_model == "pipecheckkk-ai-v2-neural-policy"


def test_v2_stop_plan_carries_active_navigation_model_into_drive_command() -> None:
    controller = DriveController()
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.9,
        frame_age_s=0.0,
        ultrasonic_distance_m=0.05,
        perception_model="depth-freespace",
    )
    plan = LocalPlan(
        action="STOP",
        steering=0.0,
        throttle=0.0,
        risk=1.0,
        confidence=0.9,
        selected_sector=4,
        candidate_scores=[0.2] * 9,
        smoothed_free_space=[0.2] * 9,
        reason="접촉 거리에서 전진 금지",
    )

    command = controller.compute_local_plan(
        observation,
        plan,
        decision_model="pipecheckkk-ai-v2-neural-policy",
    )

    assert command.action == "STOP"
    assert command.left_speed == 0.0
    assert command.right_speed == 0.0
    assert command.decision_model == "pipecheckkk-ai-v2-neural-policy"


def test_close_ultrasonic_reading_does_not_override_a_moving_local_plan() -> None:
    controller = DriveController(max_speed=0.90)
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.9,
        frame_age_s=0.0,
        ultrasonic_distance_m=0.01,
        perception_model="depth-freespace",
    )
    plan = LocalPlan(
        steering=0.0,
        throttle=0.30,
        risk=0.20,
        confidence=0.90,
        selected_sector=4,
        candidate_scores=[0.8] * 9,
        smoothed_free_space=[0.9] * 9,
        reason="카메라 자유공간이 열려 있습니다.",
    )

    command = controller.compute_local_plan(observation, plan)

    assert command.action == "AI_LOCAL_PLAN"
    assert command.left_speed == pytest.approx(0.30)
    assert command.right_speed == pytest.approx(0.30)
    assert command.safety_approved is True


def test_ai_local_plan_stop_is_not_forwarded_as_an_approved_drive() -> None:
    controller = DriveController()
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.9,
        frame_age_s=0.0,
        ultrasonic_distance_m=0.04,
        perception_model="depth-freespace",
    )
    plan = LocalPlan(
        action="STOP",
        steering=0.0,
        throttle=0.0,
        risk=1.0,
        confidence=0.9,
        selected_sector=4,
        candidate_scores=[0.0] * 9,
        smoothed_free_space=[1.0] * 9,
        reason="초음파 하드 STOP",
    )

    command = controller.compute_local_plan(observation, plan)

    assert command.action == "STOP"
    assert command.left_speed == 0.0
    assert command.right_speed == 0.0
    assert command.safety_approved is False


def test_center_error_becomes_bounded_differential_drive_command() -> None:
    controller = DriveController(base_speed=0.25, max_speed=0.40, kp=0.30, kd=0.0)

    centered = controller.compute(
        DriveObservation(
            center_error=0.0,
            perception_confidence=0.95,
            frame_age_s=0.1,
            ultrasonic_distance_m=1.0,
        ),
        dt_s=0.1,
    )
    right_curve = controller.compute(
        DriveObservation(
            center_error=0.5,
            perception_confidence=0.95,
            frame_age_s=0.1,
            ultrasonic_distance_m=1.0,
        ),
        dt_s=0.1,
    )

    assert centered.action == "FOLLOW_PIPE"
    assert centered.left_speed == pytest.approx(0.25)
    assert centered.right_speed == pytest.approx(0.25)
    assert right_curve.left_speed > right_curve.right_speed
    assert 0 <= right_curve.left_speed <= 0.4
    assert 0 <= right_curve.right_speed <= 0.4
    assert right_curve.ttl_ms == 1000
    assert (right_curve.expires_at - right_curve.issued_at).total_seconds() == 1.0
    assert right_curve.control_mode == "simulation-no-motor"


def test_stale_frame_is_converted_to_stop_before_pid_output() -> None:
    controller = DriveController()

    command = controller.compute(
        DriveObservation(
            center_error=0.8,
            perception_confidence=0.95,
            frame_age_s=3.1,
            ultrasonic_distance_m=1.0,
        ),
        dt_s=0.1,
    )

    assert command.action == "STOP"
    assert command.left_speed == 0
    assert command.right_speed == 0
    assert command.safety_approved is False
    assert "stale" in command.reason.lower()


def test_close_ultrasonic_reading_does_not_override_center_following() -> None:
    controller = DriveController()

    command = controller.compute(
        DriveObservation(
            center_error=-0.6,
            perception_confidence=0.95,
            frame_age_s=0.1,
            ultrasonic_distance_m=0.05,
        ),
        dt_s=0.1,
    )

    assert command.action == "FOLLOW_PIPE"
    assert command.left_speed > 0
    assert command.right_speed > 0
    assert command.safety_approved is True


def test_agent_recover_right_counter_steers_after_left_avoidance() -> None:
    controller = DriveController(base_speed=0.50, max_speed=0.50)
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.85,
        frame_age_s=0.1,
        ultrasonic_distance_m=0.50,
        perception_model="depth-freespace",
    )
    decision = AgentDecision(
        action=AutonomyAction.RECOVER_RIGHT,
        reason="처음 주행 방향 복원",
        mission_state=MissionState.RUNNING,
    )

    command = controller.compute_decision(observation, decision, dt_s=0.1)

    assert command.action == "RECOVER_RIGHT"
    assert command.left_speed == 0.50
    assert command.right_speed == 0.05
    assert command.safety_approved is True


def test_agent_reacquire_center_returns_to_forward_drive() -> None:
    controller = DriveController(base_speed=0.50, max_speed=0.50)
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.85,
        frame_age_s=0.1,
        ultrasonic_distance_m=0.50,
        perception_model="depth-freespace",
    )
    decision = AgentDecision(
        action=AutonomyAction.REACQUIRE_CENTER,
        reason="장애물을 통과해 직진 복귀",
        mission_state=MissionState.RUNNING,
    )

    command = controller.compute_decision(observation, decision, dt_s=0.1)

    assert command.action == "REACQUIRE_CENTER"
    assert command.left_speed == 0.50
    assert command.right_speed == 0.50
    assert command.safety_approved is True


def test_low_perception_confidence_fails_closed() -> None:
    controller = DriveController()

    command = controller.compute(
        DriveObservation(
            center_error=0.7,
            perception_confidence=0.35,
            frame_age_s=0.1,
            ultrasonic_distance_m=1.0,
        ),
        dt_s=0.1,
    )

    assert command.action == "STOP"
    assert command.left_speed == 0
    assert command.right_speed == 0
    assert command.safety_approved is False
    assert "confidence" in command.reason.lower()


def test_agent_avoid_left_becomes_bounded_differential_turn() -> None:
    controller = DriveController()
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.85,
        frame_age_s=0.1,
        ultrasonic_distance_m=0.12,
        perception_model="depth-freespace",
    )
    decision = AgentDecision(
        action=AutonomyAction.AVOID_LEFT,
        reason="왼쪽 자유공간이 더 넓습니다.",
        mission_state=MissionState.RUNNING,
    )

    command = controller.compute_decision(observation, decision, dt_s=0.1)

    assert command.action == "AVOID_LEFT"
    assert command.left_speed == 0.05
    assert command.right_speed == 0.75
    assert command.safety_approved is True


def test_agent_avoid_right_becomes_bounded_differential_turn() -> None:
    controller = DriveController()
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.85,
        frame_age_s=0.1,
        ultrasonic_distance_m=None,
        perception_model="depth-freespace",
    )
    decision = AgentDecision(
        action=AutonomyAction.AVOID_RIGHT,
        reason="오른쪽 자유공간이 더 넓습니다.",
        mission_state=MissionState.RUNNING,
    )

    command = controller.compute_decision(observation, decision, dt_s=0.1)

    assert command.action == "AVOID_RIGHT"
    assert command.left_speed == 0.75
    assert command.right_speed == 0.05
    assert command.safety_approved is True


def test_agent_continue_is_not_overridden_by_perception_or_distance_stop() -> None:
    controller = DriveController()
    observation = DriveObservation(
        center_error=0.0,
        perception_confidence=0.0,
        frame_age_s=0.1,
        ultrasonic_distance_m=0.02,
        perception_model="depth-freespace",
    )
    decision = AgentDecision(
        action=AutonomyAction.CONTINUE,
        reason="Agent가 직진 가능한 공간으로 판단했습니다.",
        mission_state=MissionState.RUNNING,
    )

    command = controller.compute_decision(observation, decision, dt_s=0.1)

    assert command.action == "CONTINUE"
    assert command.left_speed == 0.90
    assert command.right_speed == 0.90
    assert command.safety_approved is True
