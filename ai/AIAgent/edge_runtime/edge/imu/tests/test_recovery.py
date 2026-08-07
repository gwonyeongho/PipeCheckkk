from datetime import datetime, timezone
from threading import RLock

import pytest

from edge.imu.recovery import ImuObservation, ImuPhase, V2ImuRecoveryController, wrap_degrees


class FakeSensor:
    def __init__(self, observations):
        self.observations = iter(observations)
        self.dynamic_modes = []
        self.calibrated = False

    def calibrate(self, *, samples=100, sample_delay_s=0.01):
        self.calibrated = True

    def read(self):
        return next(self.observations)

    def set_dynamic_mode(self, enabled):
        self.dynamic_modes.append(bool(enabled))

    def close(self):
        pass


class FakeSafety:
    def __init__(self):
        self.safety_lock = RLock()
        self.armed = False
        self.commands = []
        self.stop_reasons = []
        self.disarm_reasons = []
        self.local_operation = None

    def stop_motion(self, reason):
        self.stop_reasons.append(reason)

    def disarm(self, reason="DISARMED"):
        self.armed = False
        self.local_operation = None
        self.disarm_reasons.append(reason)
        return reason

    def begin_local_operation(self, operation, *, now, deadline_s):
        if not 0 < deadline_s <= 60.0:
            self.disarm("INVALID_LOCAL_OPERATION_DEADLINE")
            raise ValueError("deadline")
        self.local_operation = operation
        self.armed = True

    def finish_local_operation(self, operation, reason):
        assert self.local_operation == operation
        return self.disarm(reason)

    def apply_local_signed(
        self, left, right, *, reason, now, ttl_s=0.25, local_operation=None
    ):
        if not self.armed:
            return False, "EDGE_NOT_ARMED"
        if self.local_operation is not None and local_operation != self.local_operation:
            return False, "LOCAL_OPERATION_CAPABILITY_REQUIRED"
        self.commands.append((left, right, reason, ttl_s))
        return True, "COMMAND_APPLIED"


def obs(yaw=0.0, roll=0.0, pitch=0.0, *, age=0.0, valid=True):
    return ImuObservation(yaw, roll, pitch, age, valid)


def make_controller(observations, *, settle_samples=1):
    sensor = FakeSensor(observations)
    safety = FakeSafety()
    controller = V2ImuRecoveryController(
        sensor=sensor,
        safety=safety,
        settle_samples=settle_samples,
        phase_timeout_s=15.0,
    )
    return controller, sensor, safety


def test_calibration_captures_yaw_roll_pitch_as_relative_zero():
    controller, sensor, safety = make_controller([obs(yaw=0.0, roll=4.0, pitch=-2.0)])

    status = controller.calibrate(samples=2)

    assert sensor.calibrated is True
    assert safety.armed is False
    assert status["phase"] == ImuPhase.READY
    assert status["yawDeg"] == pytest.approx(0.0)
    assert status["rollDeg"] == pytest.approx(0.0)
    assert status["pitchDeg"] == pytest.approx(0.0)
    assert status["pitchStopDeg"] == pytest.approx(35.0)
    assert status["warningPitchDeg"] == pytest.approx(34.0)
    assert status["yawLimitDeg"] is None


@pytest.mark.parametrize(
    "override",
    [
        {"pitch_stop_deg": 36.0},
        {"roll_stop_deg": 44.0},
        {"yaw_step_deg": 5.0},
    ],
)
def test_v2_imu_motion_contract_cannot_be_reconfigured(override):
    with pytest.raises(ValueError, match="fixed motion contract"):
        V2ImuRecoveryController(
            sensor=FakeSensor([obs()]),
            safety=FakeSafety(),
            **override,
        )


def test_pitch_guard_stops_at_35_degrees_not_before():
    controller, sensor, safety = make_controller(
        [obs(roll=1.0, pitch=2.0), obs(roll=1.0, pitch=36.99), obs(roll=1.0, pitch=37.0)]
    )
    controller.calibrate(samples=2)
    safety.stop_reasons.clear()
    safety.armed = True
    controller.start_pitch_guard()

    controller.poll_once(now_monotonic=1.0, now=datetime.now(timezone.utc))
    assert controller.phase is ImuPhase.PITCH_GUARD
    assert safety.stop_reasons == []

    controller.poll_once(now_monotonic=1.02, now=datetime.now(timezone.utc))
    assert controller.phase is ImuPhase.PITCH_LIMIT_REACHED
    assert controller.status()["advanceLimitTrigger"] == "PITCH"
    assert safety.stop_reasons == ["V2_PITCH_LIMIT_REACHED"]


def test_pitch_guard_starts_recovery_when_roll_reaches_positive_or_negative_45_degrees():
    for limit_roll in (45.0, -45.0):
        controller, _sensor, safety = make_controller(
            [obs(roll=0.0, pitch=0.0), obs(roll=44.99 if limit_roll > 0 else -44.99), obs(roll=limit_roll)]
        )
        controller.calibrate(samples=2)
        safety.stop_reasons.clear()
        safety.armed = True
        controller.start_pitch_guard()

        before_limit = controller.poll_once(
            now_monotonic=1.0,
            now=datetime.now(timezone.utc),
        )
        at_limit = controller.poll_once(
            now_monotonic=1.02,
            now=datetime.now(timezone.utc),
        )

        assert before_limit["phase"] == ImuPhase.PITCH_GUARD
        assert at_limit["phase"] == ImuPhase.ROLL_LIMIT_REACHED
        assert at_limit["rollDeg"] == pytest.approx(limit_roll)
        assert at_limit["rollStopDeg"] == pytest.approx(45.0)
        assert at_limit["advanceLimitTrigger"] == "ROLL"
        assert safety.stop_reasons == ["V2_ROLL_LIMIT_REACHED"]

        recovery = controller.start_recovery(now_monotonic=1.04)
        assert recovery["phase"] == ImuPhase.PRIMARY_YAW
        assert recovery["advanceLimitTrigger"] == "ROLL"


def test_pitch_guard_keeps_initial_calibration_reference_after_yaw_drift():
    controller, _sensor, safety = make_controller(
        [
            obs(yaw=0.0, pitch=0.0),
            obs(yaw=10.0, pitch=-5.27),
            obs(yaw=10.0, pitch=-34.99),
            obs(yaw=10.0, pitch=-35.0),
        ]
    )
    controller.calibrate(samples=2)
    safety.armed = True
    controller.start_yaw_step("LEFT", now_monotonic=0.0)
    reached = controller.poll_once(
        now_monotonic=0.02,
        now=datetime.now(timezone.utc),
    )
    assert reached["phase"] == ImuPhase.YAW_STEP_REACHED

    started = controller.start_pitch_guard()
    before_limit = controller.poll_once(
        now_monotonic=0.04,
        now=datetime.now(timezone.utc),
    )
    at_limit = controller.poll_once(
        now_monotonic=0.06,
        now=datetime.now(timezone.utc),
    )

    assert started["pitchDeg"] == pytest.approx(-5.27)
    assert before_limit["phase"] == ImuPhase.PITCH_GUARD
    assert before_limit["pitchDeg"] == pytest.approx(-34.99)
    assert at_limit["phase"] == ImuPhase.PITCH_LIMIT_REACHED
    assert at_limit["pitchDeg"] == pytest.approx(-35.0)


def test_yaw_step_turns_ten_degrees_then_stops_for_camera_assessment():
    controller, _sensor, safety = make_controller(
        [obs(yaw=0.0), obs(yaw=5.0), obs(yaw=10.0)]
    )
    controller.calibrate(samples=2)
    safety.armed = True

    started = controller.start_yaw_step("LEFT", now_monotonic=0.0)
    moving = controller.poll_once(now_monotonic=0.02, now=datetime.now(timezone.utc))
    reached = controller.poll_once(now_monotonic=0.04, now=datetime.now(timezone.utc))

    assert started["phase"] == ImuPhase.PIVOT_YAW
    assert started["yawTargetDeg"] == pytest.approx(10.0)
    assert moving["phase"] == ImuPhase.PIVOT_YAW
    assert safety.commands[-1][:2] == pytest.approx((-0.65, 0.65))
    assert reached["phase"] == ImuPhase.YAW_STEP_REACHED
    assert reached["yawDeg"] == pytest.approx(10.0)
    assert safety.stop_reasons[-1] == "V2_YAW_STEP_REACHED"


def test_yaw_step_targets_stay_on_ten_degree_grid_despite_detection_yaw_offset():
    controller, _sensor, safety = make_controller([obs(yaw=0.0)])
    controller.calibrate(samples=2)
    safety.armed = True

    targets = []
    for measured_yaw in (3.0, -8.0, -18.0, -28.0):
        controller.last_observation = obs(yaw=measured_yaw)
        if targets:
            controller.phase = ImuPhase.YAW_STEP_REACHED
        targets.append(controller.start_yaw_step("RIGHT")["yawTargetDeg"])

    assert targets == pytest.approx([-10.0, -20.0, -30.0, -40.0])


def test_yaw_step_direction_reversal_walks_target_back_to_original_heading():
    controller, _sensor, safety = make_controller([obs(yaw=0.0)])
    controller.calibrate(samples=2)
    safety.armed = True

    for measured_yaw in (0.0, 10.0, 20.0):
        controller.last_observation = obs(yaw=measured_yaw)
        if measured_yaw:
            controller.phase = ImuPhase.YAW_STEP_REACHED
        controller.start_yaw_step("LEFT")

    targets = []
    for measured_yaw in (30.0, 20.0, 10.0):
        controller.last_observation = obs(yaw=measured_yaw)
        controller.phase = ImuPhase.YAW_STEP_REACHED
        targets.append(controller.start_yaw_step("RIGHT")["yawTargetDeg"])

    assert targets == pytest.approx([20.0, 10.0, 0.0])


def test_yaw_step_has_no_cumulative_thirty_five_degree_limit():
    controller, _sensor, safety = make_controller([obs(yaw=0.0)])
    controller.calibrate(samples=2)
    safety.armed = True
    for measured_yaw in (0.0, 10.0, 20.0, 30.0):
        controller.last_observation = obs(yaw=measured_yaw)
        if measured_yaw:
            controller.phase = ImuPhase.YAW_STEP_REACHED
        controller.start_yaw_step("LEFT")
    controller.last_observation = obs(yaw=40.0)
    controller.phase = ImuPhase.YAW_STEP_REACHED

    status = controller.start_yaw_step("LEFT")

    assert status["yawTargetDeg"] == pytest.approx(50.0)
    assert status["yawLimitDeg"] is None


def test_recovery_can_start_early_from_pitch_guard_after_visual_clearance():
    controller, _sensor, safety = make_controller([obs(yaw=0.0)])
    controller.calibrate(samples=2)
    safety.armed = True
    controller.phase = ImuPhase.PITCH_GUARD

    status = controller.start_recovery(now_monotonic=1.0)

    assert status["phase"] == ImuPhase.PRIMARY_YAW
    assert safety.stop_reasons[-1] == "V2_RECOVERY_START"


def test_recovery_can_start_from_ready_for_normal_cruise_yaw_drift() -> None:
    controller, _sensor, safety = make_controller([obs(yaw=0.0)])
    controller.calibrate(samples=2)
    safety.armed = True

    status = controller.start_recovery(now_monotonic=1.0)

    assert status["phase"] == ImuPhase.PRIMARY_YAW
    assert safety.stop_reasons[-1] == "V2_RECOVERY_START"


def test_recovery_runs_primary_yaw_roll_final_yaw_and_keeps_session_armed_for_next_cycle():
    controller, sensor, safety = make_controller(
        [
            obs(yaw=0.0, roll=5.0, pitch=0.0),  # calibration
            obs(yaw=20.0, roll=15.0, pitch=30.0),  # pitch threshold
            obs(yaw=20.0, roll=15.0, pitch=30.0),  # primary yaw motion
            obs(yaw=1.0, roll=15.0, pitch=30.0),  # primary -> roll motion
            obs(yaw=-10.0, roll=5.0, pitch=30.0),  # roll -> final yaw motion
            obs(yaw=0.5, roll=5.0, pitch=30.0),  # final complete
            obs(yaw=0.5, roll=5.0, pitch=30.0),  # next-cycle calibration
        ]
    )
    controller.calibrate(samples=2)
    safety.armed = True
    controller.start_pitch_guard()
    controller.poll_once(now_monotonic=0.0, now=datetime.now(timezone.utc))
    controller.start_recovery(now_monotonic=0.01)

    controller.poll_once(now_monotonic=0.02, now=datetime.now(timezone.utc))
    controller.poll_once(now_monotonic=0.04, now=datetime.now(timezone.utc))
    controller.poll_once(now_monotonic=0.06, now=datetime.now(timezone.utc))
    controller.poll_once(now_monotonic=0.08, now=datetime.now(timezone.utc))

    assert safety.commands[0][:2] == pytest.approx((0.65, -0.65))
    assert safety.commands[1][:2] == pytest.approx((0.70, 0.05))
    assert safety.commands[2][:2] == pytest.approx((-0.45, 0.45))
    assert all((left, right) != (0.0, 0.0) for left, right, *_ in safety.commands)
    assert controller.phase is ImuPhase.COMPLETED
    assert safety.armed is True
    assert safety.disarm_reasons == []
    assert sensor.dynamic_modes[-1] is False

    resumed = controller.calibrate(samples=2)

    assert resumed["phase"] == ImuPhase.READY
    assert resumed["calibrated"] is True
    assert safety.armed is True


def test_wrap_boundary_uses_shortest_yaw_error():
    assert wrap_degrees(179.0 - (-170.0)) == pytest.approx(-11.0)


def test_stale_imu_fails_closed_and_disarms():
    controller, sensor, safety = make_controller([obs(), obs(age=0.21)])
    controller.calibrate(samples=2)
    safety.armed = True
    controller.start_pitch_guard()

    controller.poll_once(now_monotonic=1.0, now=datetime.now(timezone.utc))

    assert controller.phase is ImuPhase.ERROR
    assert safety.armed is False
    assert safety.disarm_reasons[-1] == "V2_IMU_STALE"
    assert sensor.dynamic_modes[-1] is False


def test_single_invalid_imu_read_stops_then_resumes_on_next_valid_sample():
    controller, _sensor, safety = make_controller(
        [obs(yaw=0.0), obs(yaw=0.0, valid=False), obs(yaw=5.0)]
    )
    controller.calibrate(samples=2)
    safety.armed = True
    controller.start_yaw_step("LEFT", now_monotonic=0.0)

    retry = controller.poll_once(now_monotonic=0.02, now=datetime.now(timezone.utc))
    resumed = controller.poll_once(now_monotonic=0.04, now=datetime.now(timezone.utc))

    assert retry["phase"] == ImuPhase.PIVOT_YAW
    assert retry["reason"] == "V2_IMU_INVALID_RETRY_1"
    assert safety.armed is True
    assert resumed["phase"] == ImuPhase.PIVOT_YAW
    assert safety.commands[-1][:2] == pytest.approx((-0.65, 0.65))


def test_four_invalid_imu_reads_stop_then_valid_sample_resumes_without_disarm():
    controller, _sensor, safety = make_controller(
        [obs(yaw=0.0), *[obs(yaw=0.0, valid=False) for _ in range(4)], obs(yaw=5.0)]
    )
    controller.calibrate(samples=2)
    safety.armed = True
    controller.start_yaw_step("LEFT", now_monotonic=0.0)

    retries = [
        controller.poll_once(now_monotonic=index * 0.02, now=datetime.now(timezone.utc))
        for index in range(1, 5)
    ]
    resumed = controller.poll_once(now_monotonic=0.10, now=datetime.now(timezone.utc))

    assert [status["reason"] for status in retries] == [
        "V2_IMU_INVALID_RETRY_1",
        "V2_IMU_INVALID_RETRY_2",
        "V2_IMU_INVALID_RETRY_3",
        "V2_IMU_INVALID_RETRY_4",
    ]
    assert resumed["phase"] == ImuPhase.PIVOT_YAW
    assert safety.armed is True


def test_five_consecutive_invalid_imu_reads_fail_closed_and_preserve_reason():
    controller, _sensor, safety = make_controller(
        [obs(yaw=0.0), *[obs(yaw=0.0, valid=False) for _ in range(5)], obs(yaw=5.0)]
    )
    controller.calibrate(samples=2)
    safety.armed = True
    controller.start_yaw_step("LEFT", now_monotonic=0.0)

    for index in range(1, 5):
        controller.poll_once(now_monotonic=index * 0.02, now=datetime.now(timezone.utc))
    failed = controller.poll_once(now_monotonic=0.10, now=datetime.now(timezone.utc))
    terminal = controller.poll_once(now_monotonic=0.12, now=datetime.now(timezone.utc))

    assert failed["phase"] == ImuPhase.ERROR
    assert failed["reason"] == "V2_IMU_INVALID"
    assert terminal["phase"] == ImuPhase.ERROR
    assert terminal["reason"] == "V2_IMU_INVALID"
    assert safety.armed is False
    assert safety.disarm_reasons[-1] == "V2_IMU_INVALID"


def test_recovery_retries_watchdog_disarm_without_losing_original_reference():
    controller, _sensor, safety = make_controller([
        obs(yaw=5.0, roll=2.0, pitch=1.0),
        obs(yaw=2.0, roll=-18.0, pitch=12.0),
    ])
    controller.calibrate(samples=2)
    original_reference = (
        controller.reference_yaw_deg,
        controller.reference_roll_deg,
        controller.reference_pitch_deg,
    )
    controller.phase = ImuPhase.ERROR
    controller.last_reason = "V2_LOCAL_COMMAND_REJECTED:EDGE_NOT_ARMED"
    safety.armed = True

    status = controller.start_recovery(now_monotonic=1.0)

    assert status["phase"] == ImuPhase.PRIMARY_YAW
    assert (
        controller.reference_yaw_deg,
        controller.reference_roll_deg,
        controller.reference_pitch_deg,
    ) == original_reference


def test_start_recovery_holds_safety_lock_through_validation_and_transition():
    class TrackingLock:
        held = False

        def __enter__(self):
            assert not self.held
            self.held = True

        def __exit__(self, *_args):
            self.held = False

    controller, sensor, safety = make_controller([obs(), obs(yaw=2.0)])
    controller.calibrate(samples=2)
    safety.armed = True
    controller.phase = ImuPhase.ERROR
    controller.last_reason = "V2_LOCAL_COMMAND_REJECTED:EDGE_NOT_ARMED"
    lock = TrackingLock()
    safety.safety_lock = lock
    original_read = sensor.read
    original_dynamic_mode = sensor.set_dynamic_mode
    sensor.read = lambda: (assert_lock_held(lock), original_read())[1]
    sensor.set_dynamic_mode = lambda enabled: (
        assert_lock_held(lock),
        original_dynamic_mode(enabled),
    )[1]

    status = controller.start_recovery(now_monotonic=1.0)

    assert status["phase"] == ImuPhase.PRIMARY_YAW
    assert lock.held is False


def assert_lock_held(lock) -> None:
    assert lock.held is True


def test_watchdog_retry_with_stale_fresh_sample_stops_disarms_and_becomes_terminal():
    controller, sensor, safety = make_controller([obs(), obs(age=0.21)])
    controller.calibrate(samples=2)
    safety.armed = True
    controller.phase = ImuPhase.ERROR
    controller.last_reason = "V2_LOCAL_COMMAND_REJECTED:EDGE_NOT_ARMED"

    status = controller.start_recovery(now_monotonic=1.0)

    assert status["phase"] == ImuPhase.ERROR
    assert status["reason"] == "V2_IMU_STALE"
    assert safety.armed is False
    assert safety.stop_reasons[-1] == "V2_IMU_STALE"
    assert safety.disarm_reasons[-1] == "V2_IMU_STALE"
    assert sensor.dynamic_modes[-1] is False


def test_watchdog_retry_read_exception_stops_disarms_and_becomes_terminal():
    controller, sensor, safety = make_controller([obs()])
    controller.calibrate(samples=2)
    safety.armed = True
    controller.phase = ImuPhase.ERROR
    controller.last_reason = "V2_LOCAL_COMMAND_REJECTED:EDGE_NOT_ARMED"

    def fail_read():
        raise OSError("i2c offline")

    sensor.read = fail_read

    status = controller.start_recovery(now_monotonic=1.0)

    assert status["phase"] == ImuPhase.ERROR
    assert status["reason"] == "V2_IMU_START_EXCEPTION:i2c offline"
    assert safety.armed is False
    assert safety.stop_reasons[-1] == "V2_IMU_START_EXCEPTION:i2c offline"
    assert safety.disarm_reasons[-1] == "V2_IMU_START_EXCEPTION:i2c offline"


def test_non_whitelisted_error_cannot_start_recovery_and_fails_closed():
    controller, _sensor, safety = make_controller([obs()])
    controller.calibrate(samples=2)
    safety.armed = True
    controller.phase = ImuPhase.ERROR
    controller.last_reason = "V2_LOCAL_COMMAND_REJECTED:EDGE_NOT_ARMED_EXTRA"

    with pytest.raises(RuntimeError, match="requires ready"):
        controller.start_recovery(now_monotonic=1.0)

    assert safety.armed is False
    assert safety.stop_reasons[-1] == "V2_LOCAL_COMMAND_REJECTED:EDGE_NOT_ARMED_EXTRA"
    assert safety.disarm_reasons[-1] == "V2_LOCAL_COMMAND_REJECTED:EDGE_NOT_ARMED_EXTRA"


def test_recover_path_atomically_validates_fresh_imu_starts_lease_and_arms() -> None:
    controller, _sensor, safety = make_controller([obs(yaw=5.0), obs(yaw=8.0)])
    controller.calibrate(samples=2)

    status = controller.start_local_recovery(
        now_monotonic=10.0,
        now=datetime(2026, 8, 6, tzinfo=timezone.utc),
        deadline_s=45.0,
    )

    assert status["phase"] == ImuPhase.PRIMARY_YAW
    assert status["localOperation"] == "RECOVER_PATH"
    assert status["operationDeadlineS"] == pytest.approx(45.0)
    assert safety.armed is True
    assert safety.local_operation == "RECOVER_PATH"
    assert controller.relative_yaw_deg == pytest.approx(3.0)


def test_recover_path_accepts_recorded_yaw_step_checkpoint_without_recalibration() -> None:
    controller, _sensor, safety = make_controller([obs(), obs(yaw=-16.25, roll=-24.72)])
    controller.calibrate(samples=2)
    original_references = (
        controller.reference_yaw_deg,
        controller.reference_roll_deg,
        controller.reference_pitch_deg,
    )
    controller.phase = ImuPhase.YAW_STEP_REACHED

    status = controller.start_local_recovery(
        now_monotonic=10.0,
        now=datetime(2026, 8, 6, tzinfo=timezone.utc),
        deadline_s=60.0,
    )

    assert status["phase"] == ImuPhase.PRIMARY_YAW
    assert status["localOperation"] == "RECOVER_PATH"
    assert safety.armed is True
    assert (
        controller.reference_yaw_deg,
        controller.reference_roll_deg,
        controller.reference_pitch_deg,
    ) == original_references


def test_recover_path_startup_with_stale_imu_fails_closed_without_lease() -> None:
    controller, sensor, safety = make_controller([obs(), obs(age=0.21)])
    controller.calibrate(samples=2)

    status = controller.start_local_recovery(
        now_monotonic=1.0,
        now=datetime(2026, 8, 6, tzinfo=timezone.utc),
        deadline_s=60.0,
    )

    assert status["phase"] == ImuPhase.ERROR
    assert status["reason"] == "V2_IMU_STALE"
    assert safety.armed is False
    assert safety.local_operation is None
    assert safety.stop_reasons[-1] == "V2_IMU_STALE"
    assert sensor.dynamic_modes[-1] is False


def test_recover_path_single_invalid_imu_sample_is_terminal_without_retry() -> None:
    controller, _sensor, safety = make_controller([obs(), obs(), obs(valid=False)])
    controller.calibrate(samples=2)
    controller.start_local_recovery(
        now_monotonic=1.0,
        now=datetime(2026, 8, 6, tzinfo=timezone.utc),
        deadline_s=60.0,
    )

    status = controller.poll_once(
        now_monotonic=1.02,
        now=datetime(2026, 8, 6, tzinfo=timezone.utc),
    )

    assert status["phase"] == ImuPhase.ERROR
    assert status["reason"] == "V2_IMU_INVALID"
    assert safety.armed is False
    assert safety.local_operation is None
    assert status["localOperation"] is None


def test_recover_path_absolute_deadline_fails_closed_even_between_phase_timeouts() -> None:
    controller, _sensor, safety = make_controller([obs(), obs(), obs(yaw=20.0)])
    controller.calibrate(samples=2)
    controller.start_local_recovery(
        now_monotonic=10.0,
        now=datetime(2026, 8, 6, tzinfo=timezone.utc),
        deadline_s=20.0,
    )

    status = controller.poll_once(
        now_monotonic=30.0,
        now=datetime(2026, 8, 6, tzinfo=timezone.utc),
    )

    assert status["phase"] == ImuPhase.ERROR
    assert status["reason"] == "V2_RECOVER_PATH_DEADLINE"
    assert safety.armed is False
    assert safety.local_operation is None


def test_recover_path_completion_stops_disarms_and_clears_lease() -> None:
    controller, sensor, safety = make_controller(
        [obs(), obs(), obs(yaw=20.0), obs(yaw=0.0, roll=10.0), obs(), obs()]
    )
    controller.calibrate(samples=2)
    controller.start_local_recovery(
        now_monotonic=0.0,
        now=datetime(2026, 8, 6, tzinfo=timezone.utc),
        deadline_s=60.0,
    )

    for tick in (0.02, 0.04, 0.06, 0.08):
        status = controller.poll_once(
            now_monotonic=tick,
            now=datetime(2026, 8, 6, tzinfo=timezone.utc),
        )

    assert status["phase"] == ImuPhase.COMPLETED
    assert safety.commands[0][3] == pytest.approx(0.25)
    assert safety.armed is False
    assert safety.local_operation is None
    assert safety.disarm_reasons[-1] == "V2_POSE_RECOVERED"
    assert status["localOperation"] is None
    assert status["operationDeadlineS"] is None
    assert sensor.dynamic_modes[-1] is False


def test_watchdog_retry_transition_exception_stops_disarms_and_becomes_terminal():
    controller, sensor, safety = make_controller([obs(), obs()])
    controller.calibrate(samples=2)
    safety.armed = True
    controller.phase = ImuPhase.ERROR
    controller.last_reason = "V2_LOCAL_COMMAND_REJECTED:EDGE_NOT_ARMED"

    def fail_dynamic_mode(_enabled):
        raise OSError("dynamic mode failed")

    sensor.set_dynamic_mode = fail_dynamic_mode

    status = controller.start_recovery(now_monotonic=1.0)

    assert status["phase"] == ImuPhase.ERROR
    assert status["reason"] == "V2_IMU_START_EXCEPTION:dynamic mode failed"
    assert safety.armed is False
    assert safety.stop_reasons[-1] == "V2_IMU_START_EXCEPTION:dynamic mode failed"
    assert safety.disarm_reasons[-1] == "V2_IMU_START_EXCEPTION:dynamic mode failed"


def test_reference_transfer_recalibrates_sensor_bias_but_preserves_relative_pose() -> None:
    captured_at = datetime(2026, 8, 6, 12, 0, tzinfo=timezone.utc)
    controller, sensor, safety = make_controller([obs(yaw=12.0, roll=-6.0, pitch=14.0)])
    state = {
        "version": 1,
        "nonce": "checkpoint-12",
        "capturedAt": captured_at.isoformat(),
        "phase": "COMPLETED",
        "relativeYawDeg": 2.9,
        "relativeRollDeg": -4.9,
        "relativePitchDeg": 15.0,
    }

    status = controller.restore_reference_state(state, now=captured_at, max_age_s=300.0)

    assert sensor.calibrated is True
    assert status["phase"] == ImuPhase.COMPLETED
    assert status["yawDeg"] == pytest.approx(2.9)
    assert status["rollDeg"] == pytest.approx(-4.9)
    assert status["pitchDeg"] == pytest.approx(15.0)
    assert status["referenceRestored"] is True
    assert safety.armed is False


def test_reference_transfer_rejects_expired_or_non_completed_state() -> None:
    now = datetime(2026, 8, 6, 12, 10, tzinfo=timezone.utc)
    base = {
        "version": 1,
        "nonce": "checkpoint-12",
        "capturedAt": datetime(2026, 8, 6, 12, 0, tzinfo=timezone.utc).isoformat(),
        "phase": "COMPLETED",
        "relativeYawDeg": 2.9,
        "relativeRollDeg": -4.9,
        "relativePitchDeg": 15.0,
    }
    controller, _sensor, safety = make_controller([obs()])

    with pytest.raises(RuntimeError, match="expired"):
        controller.restore_reference_state(base, now=now, max_age_s=300.0)
    assert controller.phase is ImuPhase.UNCALIBRATED
    assert safety.armed is False

    controller, _sensor, _safety = make_controller([obs()])
    invalid_phase = {**base, "capturedAt": now.isoformat(), "phase": "READY"}
    with pytest.raises(RuntimeError, match="COMPLETED"):
        controller.restore_reference_state(invalid_phase, now=now, max_age_s=300.0)


def test_yaw_scan_360_starts_from_completed_and_tracks_clockwise_wraps_until_home() -> None:
    now = datetime(2026, 8, 6, 12, 0, tzinfo=timezone.utc)
    controller, sensor, safety = make_controller(
        [
            obs(),
            obs(yaw=2.9, roll=-4.9, pitch=15.0),
            obs(yaw=-100.0, roll=-4.9, pitch=15.0),
            obs(yaw=170.0, roll=-4.9, pitch=15.0),
            obs(yaw=5.0, roll=-4.9, pitch=15.0),
            obs(yaw=-2.0, roll=-4.9, pitch=15.0),
        ]
    )
    controller.calibrate(samples=2)
    controller.phase = ImuPhase.COMPLETED

    started = controller.start_yaw_scan_360(now=now, now_monotonic=10.0, deadline_s=45.0)
    statuses = [
        controller.poll_once(now=now, now_monotonic=tick)
        for tick in (10.02, 10.04, 10.06, 10.08)
    ]

    assert started["phase"] == ImuPhase.YAW_SCAN_360
    assert started["localOperation"] == "YAW_SCAN_360"
    assert statuses[-2]["scanAccumulatedClockwiseDeg"] == pytest.approx(357.9)
    assert statuses[-2]["phase"] == ImuPhase.YAW_SCAN_360
    assert statuses[-1]["phase"] == ImuPhase.COMPLETED
    assert statuses[-1]["scanAccumulatedClockwiseDeg"] == pytest.approx(364.9)
    assert safety.commands[0][:2] == pytest.approx((0.80, -0.80))
    assert all(command[:2] == pytest.approx((0.80, -0.80)) for command in safety.commands)
    assert safety.armed is False
    assert safety.local_operation is None
    assert sensor.dynamic_modes[-1] is False


@pytest.mark.parametrize(
    ("bad_observation", "reason"),
    [
        (obs(valid=False), "V2_IMU_INVALID"),
        (obs(roll=45.0), "V2_YAW_SCAN_ROLL_LIMIT"),
        (obs(pitch=35.0), "V2_YAW_SCAN_PITCH_LIMIT"),
    ],
)
def test_yaw_scan_360_invalid_imu_or_attitude_limit_fails_closed_without_retry(
    bad_observation, reason
) -> None:
    now = datetime(2026, 8, 6, 12, 0, tzinfo=timezone.utc)
    controller, _sensor, safety = make_controller([obs(), obs(), bad_observation, obs()])
    controller.calibrate(samples=2)
    controller.phase = ImuPhase.COMPLETED
    controller.start_yaw_scan_360(now=now, now_monotonic=0.0, deadline_s=45.0)

    failed = controller.poll_once(now=now, now_monotonic=0.02)
    terminal = controller.poll_once(now=now, now_monotonic=0.04)

    assert failed["phase"] == ImuPhase.ERROR
    assert failed["reason"] == reason
    assert terminal["phase"] == ImuPhase.ERROR
    assert safety.armed is False
    assert safety.local_operation is None


def test_yaw_scan_360_sensor_exception_fails_closed_without_retry() -> None:
    now = datetime(2026, 8, 6, 12, 0, tzinfo=timezone.utc)
    controller, sensor, safety = make_controller([obs(), obs()])
    controller.calibrate(samples=2)
    controller.phase = ImuPhase.COMPLETED
    controller.start_yaw_scan_360(now=now, now_monotonic=0.0, deadline_s=45.0)

    def fail_read():
        raise OSError("i2c offline")

    sensor.read = fail_read
    status = controller.poll_once(now=now, now_monotonic=0.02)

    assert status["phase"] == ImuPhase.ERROR
    assert status["reason"] == "V2_IMU_RUNTIME_EXCEPTION:i2c offline"
    assert safety.armed is False
    assert safety.local_operation is None
