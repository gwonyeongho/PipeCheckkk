from datetime import datetime, timedelta, timezone

import pytest

from edge.motor.local_safety import LocalSafetySupervisor, MotorCommand


class RecordingMotor:
    def __init__(self) -> None:
        self.applied: list[tuple[float, float]] = []
        self.stop_count = 0

    def set_speeds(self, left: float, right: float) -> None:
        self.applied.append((left, right))

    def stop(self) -> None:
        self.stop_count += 1

    def close(self) -> None:
        self.stop()


def command(
    now: datetime,
    *,
    sequence: int = 1,
    expires_delta_ms: int = 300,
    action: str = "FOLLOW_PIPE",
    left: float = 0.12,
    right: float = 0.10,
) -> MotorCommand:
    return MotorCommand(
        command_id=f"cmd-{sequence}",
        mission_id="mission-1",
        sequence=sequence,
        action=action,
        left_speed=left,
        right_speed=right,
        issued_at=now,
        expires_at=now + timedelta(milliseconds=expires_delta_ms),
    )


def test_non_stop_command_requires_arm_and_recent_heartbeat() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor, heartbeat_timeout_ms=500)

    rejected = safety.apply(command(now), now=now)
    assert rejected.accepted is False
    assert rejected.reason == "EDGE_NOT_ARMED"
    assert motor.applied == []

    safety.arm()
    safety.heartbeat(now=now)
    accepted = safety.apply(command(now), now=now)

    assert accepted.accepted is True
    assert accepted.applied_left_speed == pytest.approx(0.12)
    assert accepted.applied_right_speed == pytest.approx(0.10)
    assert motor.applied == [(0.12, 0.10)]


def test_expired_or_replayed_command_fails_closed() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    safety.arm()
    safety.heartbeat(now=now)

    expired = safety.apply(command(now, expires_delta_ms=-1), now=now)
    assert expired.accepted is False
    assert expired.reason == "COMMAND_EXPIRED"

    first = safety.apply(command(now, sequence=2), now=now)
    replay = safety.apply(command(now, sequence=2), now=now)
    assert first.accepted is True
    assert replay.accepted is False
    assert replay.reason == "INVALID_SEQUENCE"
    assert motor.stop_count >= 2


def test_command_ttl_stops_motor_even_when_heartbeat_is_still_alive() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor, heartbeat_timeout_ms=500)
    safety.arm()
    safety.heartbeat(now=now)
    assert safety.apply(command(now, expires_delta_ms=300), now=now).accepted is True

    safety.heartbeat(now=now + timedelta(milliseconds=250))
    reason = safety.watchdog_tick(now=now + timedelta(milliseconds=301))

    assert reason == "COMMAND_TTL_EXPIRED"
    assert safety.armed is True
    assert motor.stop_count >= 3


def test_watchdog_and_estop_override_motion() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor, heartbeat_timeout_ms=500)
    safety.arm()
    safety.heartbeat(now=now)
    assert safety.apply(command(now), now=now).accepted is True

    watchdog = safety.watchdog_tick(now=now + timedelta(milliseconds=501))
    assert watchdog == "HEARTBEAT_TIMEOUT"
    assert safety.armed is False

    safety.arm()
    safety.heartbeat(now=now)
    safety.set_emergency_stop(True)
    rejected = safety.apply(command(now, sequence=2), now=now)
    assert rejected.accepted is False
    assert rejected.reason == "EMERGENCY_STOP"
    assert safety.armed is False


def test_arm_grants_one_heartbeat_window_before_watchdog_disarms() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor, heartbeat_timeout_ms=500)

    safety.arm(now=now)

    assert safety.watchdog_tick(now=now + timedelta(milliseconds=400)) is None
    assert safety.armed is True
    assert safety.watchdog_tick(now=now + timedelta(milliseconds=501)) == "HEARTBEAT_TIMEOUT"
    assert safety.armed is False


def test_default_watchdog_tolerates_a_subsecond_heartbeat_jitter() -> None:
    now = datetime(2026, 8, 5, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)

    safety.arm(now=now)

    assert safety.watchdog_tick(now=now + timedelta(milliseconds=750)) is None
    assert safety.armed is True
    assert safety.watchdog_tick(now=now + timedelta(milliseconds=1001)) == "HEARTBEAT_TIMEOUT"
    assert safety.armed is False


def test_arm_starts_a_new_sequence_session_after_emergency_stop_sequence() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    emergency_stop = command(now, sequence=999999, action="STOP")
    safety.apply(emergency_stop, now=now)
    assert safety.last_sequence == 999999

    safety.arm()

    assert safety.last_sequence == -1
    assert safety.armed is True


def test_ultrasonic_none_does_not_block_motion_in_an_open_pipe() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    safety.arm(now=now)
    safety.heartbeat(now=now)
    safety.update_ultrasonic(None)

    ack = safety.apply(command(now), now=now)

    assert ack.accepted is True
    assert motor.applied == [(0.12, 0.10)]


def test_ultrasonic_hard_stop_preempts_valid_motor_command() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor, ultrasonic_stop_m=0.10)
    safety.arm(now=now)
    safety.heartbeat(now=now)
    safety.update_ultrasonic(0.10)

    ack = safety.apply(command(now), now=now)

    assert ack.accepted is False
    assert ack.reason == "ULTRASONIC_HARD_STOP"
    assert motor.applied == []
    assert safety.front_distance_m == 0.10


def test_default_ultrasonic_hard_stop_blocks_motion_at_ten_centimeters() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    safety.arm(now=now)
    safety.heartbeat(now=now)
    safety.update_ultrasonic(0.01)

    ack = safety.apply(command(now), now=now)

    assert ack.accepted is False
    assert ack.reason == "ULTRASONIC_HARD_STOP"
    assert motor.applied == []


@pytest.mark.parametrize("invalid_distance", [float("nan"), float("inf"), -0.01])
def test_invalid_ultrasonic_reading_stops_and_rejects_motion(invalid_distance) -> None:
    now = datetime(2026, 8, 5, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    safety.arm(now=now)
    safety.heartbeat(now=now)

    safety.update_ultrasonic(invalid_distance)
    ack = safety.apply(command(now), now=now)

    assert ack.accepted is False
    assert ack.reason == "ULTRASONIC_INVALID"
    assert motor.applied == []


@pytest.mark.parametrize("distance", [float("nan"), float("inf"), -0.01, 0.10])
def test_ultrasonic_safety_also_blocks_pi_local_imu_motion(distance) -> None:
    now = datetime(2026, 8, 5, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    safety.arm(now=now)
    safety.heartbeat(now=now)
    safety.update_ultrasonic(distance)

    accepted, reason = safety.apply_local_signed(
        -0.65,
        0.65,
        reason="V2_PRIMARY_YAW",
        now=now,
    )

    assert accepted is False
    assert reason in {"ULTRASONIC_INVALID", "ULTRASONIC_HARD_STOP"}
    assert motor.applied == []


@pytest.mark.parametrize(
    "action",
    [
        "CONTINUE",
        "BYPASS_OBSTACLE",
        "AI_LOCAL_PLAN",
        "RECOVER_LEFT",
        "RECOVER_RIGHT",
    ],
)
def test_edge_accepts_current_agent_navigation_actions(action: str) -> None:
    now = datetime(2026, 7, 27, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    safety.arm(now=now)
    safety.heartbeat(now=now)

    ack = safety.apply(command(now, action=action), now=now)

    assert ack.accepted is True
    assert ack.reason == "COMMAND_APPLIED"


def test_backward_action_applies_negative_internal_motor_speeds() -> None:
    now = datetime(2026, 7, 27, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    safety.arm(now=now)
    safety.heartbeat(now=now)

    ack = safety.apply(
        command(now, action="BACKWARD", left=0.20, right=0.20),
        now=now,
    )

    assert ack.accepted is True
    assert ack.reason == "COMMAND_APPLIED"
    assert ack.applied_left_speed == pytest.approx(0.20)
    assert ack.applied_right_speed == pytest.approx(0.20)
    assert motor.applied == [(-0.20, -0.20)]


def test_real_motor_speed_is_clamped_to_keyboard_ninety_percent() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    safety.arm()
    safety.heartbeat(now=now)

    ack = safety.apply(command(now, left=1.0, right=0.6), now=now)

    assert ack.accepted is True
    assert ack.applied_left_speed == pytest.approx(0.90)
    assert ack.applied_right_speed == pytest.approx(0.60)
    assert motor.applied == [(0.90, 0.60)]


@pytest.mark.parametrize("action", ["V2_PIVOT_LEFT", "V2_PIVOT_RIGHT"])
def test_legacy_v2_continuous_pivot_actions_are_rejected(action) -> None:
    now = datetime(2026, 8, 4, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    safety.arm(now=now)
    safety.heartbeat(now=now)

    ack = safety.apply(command(now, action=action, left=0.65, right=0.65), now=now)

    assert ack.accepted is False
    assert ack.reason == "ACTION_NOT_ALLOWED"
    assert motor.applied == []


def test_pi_local_imu_command_requires_arm_heartbeat_and_signed_hard_cap() -> None:
    now = datetime(2026, 8, 4, tzinfo=timezone.utc)
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor, max_speed=0.70)

    assert safety.apply_local_signed(-0.65, 0.65, reason="V2_PRIMARY_YAW", now=now) == (
        False,
        "EDGE_NOT_ARMED",
    )
    safety.arm(now=now)
    safety.heartbeat(now=now)
    assert safety.apply_local_signed(-0.65, 0.65, reason="V2_PRIMARY_YAW", now=now) == (
        True,
        "COMMAND_APPLIED",
    )
    assert motor.applied == [(-0.65, 0.65)]
    assert safety.apply_local_signed(-0.71, 0.65, reason="V2_BAD", now=now) == (
        False,
        "LOCAL_SPEED_LIMIT",
    )
    assert motor.stop_count >= 2
