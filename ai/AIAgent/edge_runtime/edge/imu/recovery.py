from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import math
import time
from typing import Any, Protocol


@dataclass(frozen=True)
class ImuObservation:
    yaw_deg: float
    roll_deg: float
    pitch_deg: float
    age_s: float
    valid: bool = True


class ImuSensor(Protocol):
    def calibrate(self, *, samples: int = 100, sample_delay_s: float = 0.01) -> None: ...

    def read(self) -> ImuObservation: ...

    def set_dynamic_mode(self, enabled: bool) -> None: ...

    def close(self) -> None: ...


class ImuSafety(Protocol):
    armed: bool
    safety_lock: Any

    def stop_motion(self, reason: str) -> None: ...

    def disarm(self, reason: str = "DISARMED") -> str: ...

    def apply_local_signed(
        self,
        left: float,
        right: float,
        *,
        reason: str,
        now: datetime,
        ttl_s: float = 0.25,
    ) -> tuple[bool, str]: ...


class ImuPhase(StrEnum):
    UNCALIBRATED = "UNCALIBRATED"
    READY = "READY"
    PIVOT_YAW = "PIVOT_YAW"
    YAW_STEP_REACHED = "YAW_STEP_REACHED"
    PITCH_GUARD = "PITCH_GUARD"
    PITCH_LIMIT_REACHED = "PITCH_LIMIT_REACHED"
    ROLL_LIMIT_REACHED = "ROLL_LIMIT_REACHED"
    PRIMARY_YAW = "PRIMARY_YAW"
    ROLL_RECOVERY = "ROLL_RECOVERY"
    FINAL_YAW = "FINAL_YAW"
    COMPLETED = "COMPLETED"
    ERROR = "ERROR"


def wrap_degrees(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


class V2ImuRecoveryController:
    """Pi-local V2 pitch guard and yaw→roll→yaw pose recovery controller."""

    def __init__(
        self,
        *,
        sensor: ImuSensor,
        safety: ImuSafety,
        pitch_stop_deg: float = 35.0,
        roll_stop_deg: float = 45.0,
        yaw_step_deg: float = 10.0,
        yaw_limit_deg: float = 35.0,
        yaw_tolerance_deg: float = 3.0,
        roll_tolerance_deg: float = 3.0,
        settle_samples: int = 10,
        stale_after_s: float = 0.2,
        invalid_retry_limit: int = 5,
        phase_timeout_s: float = 15.0,
        turn_power: float = 0.65,
        slow_turn_power: float = 0.45,
        slow_threshold_deg: float = 15.0,
        roll_outer_power: float = 0.70,
        roll_inner_power: float = 0.05,
    ) -> None:
        finite_positive = (
            pitch_stop_deg,
            roll_stop_deg,
            yaw_step_deg,
            yaw_limit_deg,
            yaw_tolerance_deg,
            roll_tolerance_deg,
            stale_after_s,
            phase_timeout_s,
            turn_power,
            slow_turn_power,
            slow_threshold_deg,
            roll_outer_power,
        )
        if not all(math.isfinite(value) and value > 0 for value in finite_positive):
            raise ValueError("V2 IMU limits must be finite and positive")
        if (
            settle_samples < 1
            or invalid_retry_limit < 1
            or not 0 <= roll_inner_power < roll_outer_power <= 0.70
        ):
            raise ValueError("invalid V2 IMU settling or roll powers")
        if max(turn_power, slow_turn_power) > 0.70 or phase_timeout_s > 15.0:
            raise ValueError("V2 IMU power or timeout exceeds hard limit")
        if (pitch_stop_deg, roll_stop_deg, yaw_step_deg, yaw_limit_deg) != (
            35.0,
            45.0,
            10.0,
            35.0,
        ):
            raise ValueError(
                "V2 fixed motion contract requires pitch=35, roll=45, "
                "yaw-step=10, yaw-limit=35"
            )
        self.sensor = sensor
        self.safety = safety
        self.pitch_stop_deg = pitch_stop_deg
        self.roll_stop_deg = roll_stop_deg
        self.yaw_step_deg = yaw_step_deg
        self.yaw_limit_deg = yaw_limit_deg
        self.yaw_tolerance_deg = yaw_tolerance_deg
        self.roll_tolerance_deg = roll_tolerance_deg
        self.settle_samples = settle_samples
        self.stale_after_s = stale_after_s
        self.invalid_retry_limit = invalid_retry_limit
        self.phase_timeout_s = phase_timeout_s
        self.turn_power = turn_power
        self.slow_turn_power = slow_turn_power
        self.slow_threshold_deg = slow_threshold_deg
        self.roll_outer_power = roll_outer_power
        self.roll_inner_power = roll_inner_power
        self.phase = ImuPhase.UNCALIBRATED
        self.reference_yaw_deg: float | None = None
        self.reference_roll_deg: float | None = None
        self.reference_pitch_deg: float | None = None
        self._pitch_guard_reference_deg: float | None = None
        self._advance_limit_trigger: str | None = None
        self.last_observation: ImuObservation | None = None
        self.last_reason = "IMU_NOT_CALIBRATED"
        self._settled = 0
        self._invalid_reads = 0
        self._phase_started_at: float | None = None
        self._yaw_target_deg: float | None = None
        self._yaw_direction = 0

    def calibrate(self, *, samples: int = 100) -> dict[str, object]:
        recovery_cycle_resume = self.safety.armed and self.phase is ImuPhase.COMPLETED
        if self.safety.armed and not recovery_cycle_resume:
            raise RuntimeError("disarm before IMU calibration")
        self.safety.stop_motion(
            "V2_RECOVERY_CYCLE_RECALIBRATION"
            if recovery_cycle_resume
            else "V2_IMU_CALIBRATION"
        )
        self.sensor.set_dynamic_mode(False)
        self.sensor.calibrate(samples=samples)
        observation = self.sensor.read()
        self._validate_observation(observation)
        self.last_observation = observation
        self.reference_yaw_deg = wrap_degrees(observation.yaw_deg)
        self.reference_roll_deg = observation.roll_deg
        self.reference_pitch_deg = observation.pitch_deg
        self._pitch_guard_reference_deg = observation.pitch_deg
        self._advance_limit_trigger = None
        self.phase = ImuPhase.READY
        self.last_reason = "V2_IMU_CALIBRATED"
        self._settled = 0
        self._invalid_reads = 0
        self._phase_started_at = None
        self._yaw_target_deg = None
        self._yaw_direction = 0
        return self.status()

    def start_yaw_step(
        self,
        direction: str,
        *,
        now_monotonic: float | None = None,
    ) -> dict[str, object]:
        self._require_calibrated()
        if not self.safety.armed:
            raise RuntimeError("arm before starting V2 yaw step")
        if self.phase not in {ImuPhase.READY, ImuPhase.YAW_STEP_REACHED}:
            raise RuntimeError(f"cannot start yaw step from {self.phase}")
        normalized = direction.upper()
        if normalized not in {"LEFT", "RIGHT"}:
            raise ValueError("V2 yaw direction must be LEFT or RIGHT")
        current = self.relative_yaw_deg
        if current is None:
            raise RuntimeError("V2 relative yaw is unavailable")
        sign = 1 if normalized == "LEFT" else -1
        if self._yaw_target_deg is not None and self._yaw_direction == sign:
            if abs(self._yaw_target_deg) >= self.yaw_limit_deg - 1e-6:
                self.safety.stop_motion("V2_YAW_LIMIT_REACHED")
                raise RuntimeError("V2 yaw limit reached")
            candidate = self._yaw_target_deg + sign * self.yaw_step_deg
        else:
            candidate = sign * self.yaw_step_deg
        self._yaw_target_deg = max(-self.yaw_limit_deg, min(self.yaw_limit_deg, candidate))
        self._yaw_direction = sign
        self.sensor.set_dynamic_mode(True)
        self.phase = ImuPhase.PIVOT_YAW
        self.last_reason = "V2_YAW_STEP_ACTIVE"
        self._settled = 0
        self._phase_started_at = time.monotonic() if now_monotonic is None else now_monotonic
        return self.status()

    def start_pitch_guard(self) -> dict[str, object]:
        self._require_calibrated()
        if not self.safety.armed:
            raise RuntimeError("arm before starting V2 pitch guard")
        if self.phase not in {ImuPhase.READY, ImuPhase.YAW_STEP_REACHED, ImuPhase.PITCH_GUARD}:
            raise RuntimeError(f"cannot start pitch guard from {self.phase}")
        self.sensor.set_dynamic_mode(True)
        self.phase = ImuPhase.PITCH_GUARD
        self.last_reason = "V2_PITCH_GUARD_ACTIVE"
        return self.status()

    def start_recovery(self, *, now_monotonic: float | None = None) -> dict[str, object]:
        self._require_calibrated()
        if not self.safety.armed:
            raise RuntimeError("arm before starting V2 recovery")
        if self.phase not in {
            ImuPhase.READY,
            ImuPhase.PITCH_GUARD,
            ImuPhase.PITCH_LIMIT_REACHED,
            ImuPhase.ROLL_LIMIT_REACHED,
        }:
            raise RuntimeError(
                "V2 recovery requires ready, pitch guard, or a reached advance limit"
            )
        self.safety.stop_motion("V2_RECOVERY_START")
        self.sensor.set_dynamic_mode(True)
        self.phase = ImuPhase.PRIMARY_YAW
        self.last_reason = "V2_PRIMARY_YAW"
        self._settled = 0
        self._phase_started_at = time.monotonic() if now_monotonic is None else now_monotonic
        return self.status()

    def poll_once(
        self,
        *,
        now_monotonic: float | None = None,
        now: datetime,
    ) -> dict[str, object]:
        with self.safety.safety_lock:
            return self._poll_once_locked(now_monotonic=now_monotonic, now=now)

    def _poll_once_locked(
        self,
        *,
        now_monotonic: float | None = None,
        now: datetime,
    ) -> dict[str, object]:
        if self.phase is ImuPhase.UNCALIBRATED:
            return self.status()
        if self.phase is ImuPhase.ERROR:
            return self.status()
        observation = self.sensor.read()
        self.last_observation = observation
        finite_observation = all(
            math.isfinite(value)
            for value in (
                observation.yaw_deg,
                observation.roll_deg,
                observation.pitch_deg,
                observation.age_s,
            )
        )
        if not observation.valid and finite_observation:
            self._invalid_reads += 1
            if self._invalid_reads >= self.invalid_retry_limit:
                return self._fail("V2_IMU_INVALID")
            retry_reason = f"V2_IMU_INVALID_RETRY_{self._invalid_reads}"
            self.safety.stop_motion(retry_reason)
            self.last_reason = retry_reason
            return self.status()
        self._invalid_reads = 0
        try:
            self._validate_observation(observation)
        except RuntimeError as error:
            return self._fail(str(error))

        if self.phase in {
            ImuPhase.READY,
            ImuPhase.YAW_STEP_REACHED,
            ImuPhase.PITCH_LIMIT_REACHED,
            ImuPhase.ROLL_LIMIT_REACHED,
            ImuPhase.COMPLETED,
            ImuPhase.ERROR,
        }:
            return self.status()
        if self.phase is ImuPhase.PITCH_GUARD:
            roll = self.relative_roll_deg
            if roll is not None and abs(roll) >= self.roll_stop_deg:
                self.safety.stop_motion("V2_ROLL_LIMIT_REACHED")
                self.phase = ImuPhase.ROLL_LIMIT_REACHED
                self.last_reason = "V2_ROLL_LIMIT_REACHED"
                self._advance_limit_trigger = "ROLL"
                return self.status()
            pitch = self.relative_pitch_deg
            if pitch is not None and abs(pitch) >= self.pitch_stop_deg:
                self.safety.stop_motion("V2_PITCH_LIMIT_REACHED")
                self.phase = ImuPhase.PITCH_LIMIT_REACHED
                self.last_reason = "V2_PITCH_LIMIT_REACHED"
                self._advance_limit_trigger = "PITCH"
            return self.status()

        monotonic_now = time.monotonic() if now_monotonic is None else now_monotonic
        if (
            self._phase_started_at is not None
            and monotonic_now - self._phase_started_at > self.phase_timeout_s
        ):
            return self._fail("V2_RECOVERY_TIMEOUT")

        if self.phase is ImuPhase.PIVOT_YAW:
            target = self._yaw_target_deg
            current = self.relative_yaw_deg
            assert target is not None and current is not None
            error = wrap_degrees(target - current)
            reached = (
                abs(error) <= self.yaw_tolerance_deg
                or (self._yaw_direction > 0 and current >= target)
                or (self._yaw_direction < 0 and current <= target)
            )
            if reached:
                self.safety.stop_motion("V2_YAW_STEP_REACHED")
                self.phase = ImuPhase.YAW_STEP_REACHED
                self.last_reason = "V2_YAW_STEP_REACHED"
                self._phase_started_at = None
                return self.status()
            power = self.turn_power
            left, right = (-power, power) if error > 0 else (power, -power)
            return self._apply(left, right, "V2_YAW_STEP", now)

        for _ in range(3):
            if self.phase in {ImuPhase.PRIMARY_YAW, ImuPhase.FINAL_YAW}:
                error = self.yaw_error_deg
                assert error is not None
                if abs(error) <= self.yaw_tolerance_deg:
                    self._settled += 1
                    if self._settled < self.settle_samples:
                        self.safety.stop_motion("V2_YAW_SETTLING")
                        self.last_reason = "V2_YAW_SETTLING"
                        return self.status()
                    self._settled = 0
                    if self.phase is ImuPhase.PRIMARY_YAW:
                        self._transition(ImuPhase.ROLL_RECOVERY, monotonic_now, "V2_ROLL_RECOVERY")
                        continue
                    self.safety.stop_motion("V2_POSE_RECOVERED")
                    self.sensor.set_dynamic_mode(False)
                    self.phase = ImuPhase.COMPLETED
                    self.last_reason = "V2_POSE_RECOVERED"
                    return self.status()
                self._settled = 0
                power = (
                    self.slow_turn_power
                    if abs(error) <= self.slow_threshold_deg
                    else self.turn_power
                )
                left, right = (-power, power) if error > 0 else (power, -power)
                return self._apply(left, right, "V2_PRIMARY_YAW" if self.phase is ImuPhase.PRIMARY_YAW else "V2_FINAL_YAW", now)

            error = self.roll_error_deg
            assert error is not None
            if abs(error) <= self.roll_tolerance_deg:
                self._settled += 1
                if self._settled < self.settle_samples:
                    self.safety.stop_motion("V2_ROLL_SETTLING")
                    self.last_reason = "V2_ROLL_SETTLING"
                    return self.status()
                self._settled = 0
                self._transition(ImuPhase.FINAL_YAW, monotonic_now, "V2_FINAL_YAW")
                continue
            self._settled = 0
            if error > 0:
                left, right = self.roll_outer_power, self.roll_inner_power
            else:
                left, right = self.roll_inner_power, self.roll_outer_power
            return self._apply(left, right, "V2_ROLL_RECOVERY", now)
        return self._fail("V2_INVALID_PHASE_TRANSITION")

    def reset(self) -> dict[str, object]:
        self.safety.stop_motion("V2_IMU_RESET")
        self.sensor.set_dynamic_mode(False)
        self.reference_yaw_deg = None
        self.reference_roll_deg = None
        self.reference_pitch_deg = None
        self._pitch_guard_reference_deg = None
        self._advance_limit_trigger = None
        self.last_observation = None
        self.phase = ImuPhase.UNCALIBRATED
        self.last_reason = "V2_IMU_RESET"
        self._settled = 0
        self._phase_started_at = None
        self._yaw_target_deg = None
        self._yaw_direction = 0
        return self.status()

    def run(self, stop_event, *, poll_interval_s: float = 0.02) -> None:
        if not math.isfinite(poll_interval_s) or poll_interval_s <= 0:
            raise ValueError("IMU poll interval must be positive")
        while not stop_event.is_set():
            try:
                self.poll_once(now=datetime.now(timezone.utc))
            except Exception as error:
                self._fail(f"V2_IMU_RUNTIME_EXCEPTION:{error}")
            stop_event.wait(poll_interval_s)

    def close(self) -> None:
        try:
            self.safety.stop_motion("V2_IMU_CLOSE")
            self.sensor.set_dynamic_mode(False)
        finally:
            self.sensor.close()

    def status(self) -> dict[str, object]:
        return {
            "available": True,
            "calibrated": self.reference_yaw_deg is not None,
            "phase": self.phase,
            "reason": self.last_reason,
            "yawDeg": self.relative_yaw_deg,
            "rollDeg": self.relative_roll_deg,
            "pitchDeg": self.relative_pitch_deg,
            "yawErrorDeg": self.yaw_error_deg,
            "rollErrorDeg": self.roll_error_deg,
            "pitchStopDeg": self.pitch_stop_deg,
            "rollStopDeg": self.roll_stop_deg,
            "advanceLimitTrigger": self._advance_limit_trigger,
            "yawTargetDeg": self._yaw_target_deg,
            "yawStepDeg": self.yaw_step_deg,
            "yawLimitDeg": self.yaw_limit_deg,
            "warningPitchDeg": max(0.0, self.pitch_stop_deg - 1.0),
            "valid": self.last_observation.valid if self.last_observation else False,
            "ageS": self.last_observation.age_s if self.last_observation else None,
        }

    @property
    def relative_yaw_deg(self) -> float | None:
        if self.last_observation is None or self.reference_yaw_deg is None:
            return None
        return wrap_degrees(self.last_observation.yaw_deg - self.reference_yaw_deg)

    @property
    def relative_roll_deg(self) -> float | None:
        if self.last_observation is None or self.reference_roll_deg is None:
            return None
        return wrap_degrees(self.last_observation.roll_deg - self.reference_roll_deg)

    @property
    def relative_pitch_deg(self) -> float | None:
        if self.last_observation is None or self._pitch_guard_reference_deg is None:
            return None
        return wrap_degrees(
            self.last_observation.pitch_deg - self._pitch_guard_reference_deg
        )

    @property
    def yaw_error_deg(self) -> float | None:
        relative = self.relative_yaw_deg
        return None if relative is None else wrap_degrees(-relative)

    @property
    def roll_error_deg(self) -> float | None:
        return self.relative_roll_deg

    def _transition(self, phase: ImuPhase, now_monotonic: float, reason: str) -> None:
        self.phase = phase
        self.last_reason = reason
        self._phase_started_at = now_monotonic

    def _apply(self, left: float, right: float, reason: str, now: datetime) -> dict[str, object]:
        accepted, apply_reason = self.safety.apply_local_signed(
            left,
            right,
            reason=reason,
            now=now,
            ttl_s=0.25,
        )
        if not accepted:
            return self._fail(f"V2_LOCAL_COMMAND_REJECTED:{apply_reason}")
        self.last_reason = reason
        return self.status()

    def _validate_observation(self, observation: ImuObservation) -> None:
        values = (
            observation.yaw_deg,
            observation.roll_deg,
            observation.pitch_deg,
            observation.age_s,
        )
        if not observation.valid or not all(math.isfinite(value) for value in values):
            raise RuntimeError("V2_IMU_INVALID")
        if observation.age_s < 0 or observation.age_s > self.stale_after_s:
            raise RuntimeError("V2_IMU_STALE")

    def _require_calibrated(self) -> None:
        if None in (self.reference_yaw_deg, self.reference_roll_deg, self.reference_pitch_deg):
            raise RuntimeError("calibrate V2 IMU before use")

    def _fail(self, reason: str) -> dict[str, object]:
        self.safety.stop_motion(reason)
        self.safety.disarm(reason)
        self.sensor.set_dynamic_mode(False)
        self.phase = ImuPhase.ERROR
        self.last_reason = reason
        return self.status()
