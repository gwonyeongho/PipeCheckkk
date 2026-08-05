from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import wraps
import math
from threading import RLock
from typing import Protocol


class MotorBackend(Protocol):
    def set_speeds(self, left: float, right: float) -> None: ...

    def stop(self) -> None: ...

    def close(self) -> None: ...


def safety_locked(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self.safety_lock:
            return method(self, *args, **kwargs)

    return locked


@dataclass(frozen=True)
class MotorCommand:
    command_id: str
    mission_id: str
    sequence: int
    action: str
    left_speed: float
    right_speed: float
    issued_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class CommandAck:
    command_id: str
    sequence: int
    accepted: bool
    reason: str
    applied_left_speed: float
    applied_right_speed: float
    timestamp: datetime


class LocalSafetySupervisor:
    ALLOWED_ACTIONS = {
        "FOLLOW_PIPE",
        "SLOW_DOWN",
        "AVOID_LEFT",
        "AVOID_RIGHT",
        "BYPASS_OBSTACLE",
        "AI_LOCAL_PLAN",
        "BACKWARD",
        "CONTINUE",
        "RECOVER_LEFT",
        "RECOVER_RIGHT",
        "REACQUIRE_CENTER",
        "V2_PITCH_ADVANCE",
        "STOP",
    }

    def __init__(
        self,
        motor: MotorBackend,
        *,
        max_speed: float = 0.90,
        heartbeat_timeout_ms: int = 1000,
        ultrasonic_stop_m: float = 0.10,
    ) -> None:
        self.motor = motor
        self.safety_lock = RLock()
        self.max_speed = max_speed
        self.heartbeat_timeout = timedelta(milliseconds=heartbeat_timeout_ms)
        self.ultrasonic_stop_m = ultrasonic_stop_m

        self.armed = False
        self.emergency_stop = False
        self.last_heartbeat: datetime | None = None
        self.last_sequence = -1
        self.active_command_expires_at: datetime | None = None
        self.front_distance_m: float | None = None
        self.ultrasonic_invalid = False
        self.motor.stop()

    @safety_locked
    def arm(self, *, now: datetime | None = None) -> None:
        if self.emergency_stop:
            raise RuntimeError("Cannot arm while emergency stop is active")
        self.motor.stop()
        self.last_sequence = -1
        self.last_heartbeat = now or datetime.now(timezone.utc)
        self.active_command_expires_at = None
        self.armed = True

    @safety_locked
    def disarm(self, reason: str = "DISARMED") -> str:
        self.motor.stop()
        self.armed = False
        self.active_command_expires_at = None
        return reason

    @safety_locked
    def heartbeat(self, *, now: datetime | None = None) -> None:
        self.last_heartbeat = now or datetime.now(timezone.utc)

    @safety_locked
    def set_emergency_stop(self, active: bool) -> None:
        self.emergency_stop = active
        if active:
            self.disarm("EMERGENCY_STOP")

    @safety_locked
    def update_ultrasonic(self, distance_m: float | None) -> None:
        self.front_distance_m = distance_m
        self.ultrasonic_invalid = distance_m is not None and (
            not math.isfinite(distance_m) or distance_m < 0.0
        )
        if self.ultrasonic_invalid:
            self.motor.stop()
            self.active_command_expires_at = None
            return
        if (
            self.ultrasonic_stop_m > 0.0
            and distance_m is not None
            and distance_m <= self.ultrasonic_stop_m
        ):
            self.motor.stop()
            self.active_command_expires_at = None

    @safety_locked
    def apply(self, command: MotorCommand, *, now: datetime | None = None) -> CommandAck:
        current = now or datetime.now(timezone.utc)
        if command.action == "STOP":
            self.motor.stop()
            self.active_command_expires_at = None
            self.last_sequence = max(self.last_sequence, command.sequence)
            return self._ack(command, current, True, "STOP_APPLIED", 0.0, 0.0)
        if self.emergency_stop:
            return self._reject(command, current, "EMERGENCY_STOP")

        if self.ultrasonic_invalid:
            return self._reject(command, current, "ULTRASONIC_INVALID")

        if (
            self.ultrasonic_stop_m > 0.0
            and self.front_distance_m is not None
            and self.front_distance_m <= self.ultrasonic_stop_m
        ):
            return self._reject(command, current, "ULTRASONIC_HARD_STOP")
        if not self.armed:
            return self._reject(command, current, "EDGE_NOT_ARMED")
        if self.last_heartbeat is None or current - self.last_heartbeat > self.heartbeat_timeout:
            self.disarm("HEARTBEAT_TIMEOUT")
            return self._ack(command, current, False, "HEARTBEAT_TIMEOUT", 0.0, 0.0)
        if command.expires_at <= current:
            return self._reject(command, current, "COMMAND_EXPIRED")
        if command.issued_at > current + timedelta(seconds=1):
            return self._reject(command, current, "COMMAND_FROM_FUTURE")
        if command.sequence <= self.last_sequence:
            return self._reject(command, current, "INVALID_SEQUENCE")
        if command.action not in self.ALLOWED_ACTIONS:
            return self._reject(command, current, "ACTION_NOT_ALLOWED")
        if command.left_speed < 0 or command.right_speed < 0:
            return self._reject(command, current, "NEGATIVE_SPEED_NOT_ALLOWED")

        left = min(command.left_speed, self.max_speed)
        right = min(command.right_speed, self.max_speed)
        if command.action == "BACKWARD":
            applied_left, applied_right = -left, -right
        else:
            applied_left, applied_right = left, right
        self.motor.set_speeds(applied_left, applied_right)
        self.active_command_expires_at = command.expires_at
        self.last_sequence = command.sequence
        return self._ack(command, current, True, "COMMAND_APPLIED", left, right)

    @safety_locked
    def stop_motion(self, reason: str = "LOCAL_STOP") -> None:
        self.motor.stop()
        self.active_command_expires_at = None

    @safety_locked
    def apply_local_signed(
        self,
        left: float,
        right: float,
        *,
        reason: str,
        now: datetime,
        ttl_s: float = 0.25,
    ) -> tuple[bool, str]:
        values = (left, right, ttl_s)
        if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in values):
            self.stop_motion("LOCAL_NON_FINITE")
            return False, "LOCAL_NON_FINITE"
        if not 0 < ttl_s <= 0.25:
            self.stop_motion("LOCAL_TTL_LIMIT")
            return False, "LOCAL_TTL_LIMIT"
        if max(abs(left), abs(right)) > min(self.max_speed, 0.70):
            self.stop_motion("LOCAL_SPEED_LIMIT")
            return False, "LOCAL_SPEED_LIMIT"
        if self.emergency_stop:
            self.stop_motion("EMERGENCY_STOP")
            return False, "EMERGENCY_STOP"
        if self.ultrasonic_invalid:
            self.stop_motion("ULTRASONIC_INVALID")
            return False, "ULTRASONIC_INVALID"
        if (
            self.ultrasonic_stop_m > 0.0
            and self.front_distance_m is not None
            and self.front_distance_m <= self.ultrasonic_stop_m
        ):
            self.stop_motion("ULTRASONIC_HARD_STOP")
            return False, "ULTRASONIC_HARD_STOP"
        if not self.armed:
            self.stop_motion("EDGE_NOT_ARMED")
            return False, "EDGE_NOT_ARMED"
        if self.last_heartbeat is None or now - self.last_heartbeat > self.heartbeat_timeout:
            self.disarm("HEARTBEAT_TIMEOUT")
            return False, "HEARTBEAT_TIMEOUT"
        self.motor.set_speeds(float(left), float(right))
        self.active_command_expires_at = now + timedelta(seconds=ttl_s)
        return True, "COMMAND_APPLIED"

    @safety_locked
    def watchdog_tick(self, *, now: datetime | None = None) -> str | None:
        current = now or datetime.now(timezone.utc)
        if not self.armed:
            return None
        if self.last_heartbeat is None or current - self.last_heartbeat > self.heartbeat_timeout:
            return self.disarm("HEARTBEAT_TIMEOUT")
        if (
            self.active_command_expires_at is not None
            and current >= self.active_command_expires_at
        ):
            self.motor.stop()
            self.active_command_expires_at = None
            return "COMMAND_TTL_EXPIRED"
        return None

    def close(self) -> None:
        try:
            self.disarm("CLOSED")
        finally:
            self.motor.close()

    def _reject(self, command: MotorCommand, now: datetime, reason: str) -> CommandAck:
        self.motor.stop()
        self.active_command_expires_at = None
        return self._ack(command, now, False, reason, 0.0, 0.0)

    @staticmethod
    def _ack(
        command: MotorCommand,
        now: datetime,
        accepted: bool,
        reason: str,
        left: float,
        right: float,
    ) -> CommandAck:
        return CommandAck(
            command_id=command.command_id,
            sequence=command.sequence,
            accepted=accepted,
            reason=reason,
            applied_left_speed=left,
            applied_right_speed=right,
            timestamp=now,
        )
