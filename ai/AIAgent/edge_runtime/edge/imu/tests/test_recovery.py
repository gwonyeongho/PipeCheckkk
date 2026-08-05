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

    def stop_motion(self, reason):
        self.stop_reasons.append(reason)

    def disarm(self, reason="DISARMED"):
        self.armed = False
        self.disarm_reasons.append(reason)
        return reason

    def apply_local_signed(self, left, right, *, reason, now, ttl_s=0.25):
        if not self.armed:
            return False, "EDGE_NOT_ARMED"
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


@pytest.mark.parametrize(
    "override",
    [
        {"pitch_stop_deg": 36.0},
        {"roll_stop_deg": 44.0},
        {"yaw_step_deg": 5.0},
        {"yaw_limit_deg": 40.0},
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

    assert targets == pytest.approx([-10.0, -20.0, -30.0, -35.0])


def test_yaw_step_refuses_to_rotate_beyond_thirty_five_degrees():
    controller, _sensor, safety = make_controller([obs(yaw=0.0)])
    controller.calibrate(samples=2)
    safety.armed = True
    for measured_yaw in (0.0, 10.0, 20.0, 30.0):
        controller.last_observation = obs(yaw=measured_yaw)
        if measured_yaw:
            controller.phase = ImuPhase.YAW_STEP_REACHED
        controller.start_yaw_step("LEFT")
    controller.last_observation = obs(yaw=35.0)
    controller.phase = ImuPhase.YAW_STEP_REACHED

    with pytest.raises(RuntimeError, match="yaw limit"):
        controller.start_yaw_step("LEFT")

    assert safety.stop_reasons[-1] == "V2_YAW_LIMIT_REACHED"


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
