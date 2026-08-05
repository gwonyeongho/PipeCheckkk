from __future__ import annotations

from datetime import datetime, timezone
from hmac import compare_digest
from typing import Any

from edge.motor.local_safety import CommandAck, LocalSafetySupervisor, MotorCommand


class EdgeCommandService:
    def __init__(
        self,
        safety: LocalSafetySupervisor,
        *,
        token: str,
        imu: Any | None = None,
    ) -> None:
        if not token:
            raise ValueError("edge command token must not be empty")
        self.safety = safety
        self._token = token
        self.imu = imu

    def health(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "ok": True,
            "service": "pipecheckkk-edge-motor",
            "controlMode": "real-motor",
            "armed": self.safety.armed,
            "emergencyStop": self.safety.emergency_stop,
            "maxSpeed": self.safety.max_speed,
            "frontDistanceM": self.safety.front_distance_m,
            "ultrasonicStopM": self.safety.ultrasonic_stop_m,
            "lastSequence": self.safety.last_sequence,
        }
        payload["imu"] = (
            self.imu.status()
            if self.imu is not None
            else {"available": False, "calibrated": False, "phase": "UNAVAILABLE"}
        )
        return payload

    def imu_calibrate(
        self,
        token: str,
        payload: dict[str, Any],
    ) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            return self._unauthorized()
        if self.imu is None:
            return 409, {"ok": False, "reason": "IMU_UNAVAILABLE"}
        if self.safety.armed:
            imu_phase = self.imu.status().get("phase")
            if imu_phase != "COMPLETED":
                return 409, {"ok": False, "reason": "DISARM_BEFORE_IMU_CALIBRATION"}
        raw_samples = payload.get("samples", 100)
        if not isinstance(raw_samples, int) or not 2 <= raw_samples <= 500:
            return 400, {"ok": False, "reason": "INVALID_CALIBRATION_SAMPLES"}
        try:
            return 200, dict(self.imu.calibrate(samples=raw_samples))
        except Exception as error:
            self.safety.disarm("IMU_CALIBRATION_FAILED")
            return 409, {
                "ok": False,
                "reason": "IMU_CALIBRATION_FAILED",
                "detail": str(error),
            }

    def imu_start_yaw_step(
        self,
        token: str,
        payload: dict[str, Any],
    ) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            return self._unauthorized()
        if self.imu is None:
            return 409, {"ok": False, "reason": "IMU_UNAVAILABLE"}
        direction = payload.get("direction")
        if direction not in {"LEFT", "RIGHT"}:
            self.safety.stop_motion("IMU_YAW_STEP_INVALID_DIRECTION")
            return 400, {"ok": False, "reason": "IMU_YAW_STEP_INVALID_DIRECTION"}
        try:
            return 200, dict(self.imu.start_yaw_step(direction))
        except Exception as error:
            self.safety.stop_motion("IMU_YAW_STEP_REJECTED")
            return 409, {
                "ok": False,
                "reason": "IMU_YAW_STEP_REJECTED",
                "detail": str(error),
            }

    def imu_start_pitch_guard(self, token: str) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            return self._unauthorized()
        if self.imu is None:
            return 409, {"ok": False, "reason": "IMU_UNAVAILABLE"}
        try:
            return 200, dict(self.imu.start_pitch_guard())
        except Exception as error:
            self.safety.stop_motion("IMU_PITCH_GUARD_REJECTED")
            return 409, {
                "ok": False,
                "reason": "IMU_PITCH_GUARD_REJECTED",
                "detail": str(error),
            }

    def imu_start_recovery(self, token: str) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            return self._unauthorized()
        if self.imu is None:
            return 409, {"ok": False, "reason": "IMU_UNAVAILABLE"}
        try:
            return 200, dict(self.imu.start_recovery())
        except Exception as error:
            self.safety.stop_motion("IMU_RECOVERY_REJECTED")
            return 409, {
                "ok": False,
                "reason": "IMU_RECOVERY_REJECTED",
                "detail": str(error),
            }

    def imu_reset(self, token: str) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            return self._unauthorized()
        if self.imu is None:
            return 409, {"ok": False, "reason": "IMU_UNAVAILABLE"}
        if self.safety.armed:
            return 409, {"ok": False, "reason": "DISARM_BEFORE_IMU_RESET"}
        return 200, dict(self.imu.reset())

    def arm(self, token: str) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            return self._unauthorized()
        try:
            self.safety.arm()
        except RuntimeError as error:
            return 409, {"armed": False, "reason": str(error)}
        return 200, {"armed": True, "reason": "ARMED"}

    def disarm(self, token: str) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            return self._unauthorized()
        reason = self.safety.disarm()
        return 200, {"armed": False, "reason": reason}

    def heartbeat(
        self,
        token: str,
        *,
        now: datetime | None = None,
    ) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            return self._unauthorized()
        self.safety.heartbeat(now=now)
        return 200, {"ok": True, "armed": self.safety.armed}

    def command(
        self,
        token: str,
        payload: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            self.safety.disarm("UNAUTHORIZED")
            return self._unauthorized()
        current = now or datetime.now(timezone.utc)
        try:
            command = self._parse_command(payload)
        except (KeyError, TypeError, ValueError):
            self.safety.disarm("MALFORMED_COMMAND")
            return 400, {
                "commandId": str(payload.get("commandId", "unknown")),
                "sequence": int(payload.get("sequence", -1))
                if isinstance(payload.get("sequence", -1), int)
                else -1,
                "accepted": False,
                "reason": "MALFORMED_COMMAND",
                "appliedLeftSpeed": 0.0,
                "appliedRightSpeed": 0.0,
                "timestamp": current.isoformat(),
            }
        with self.safety.safety_lock:
            if command.action.startswith("V2_"):
                if self.imu is None:
                    self.safety.disarm("V2_IMU_UNAVAILABLE")
                    return 409, self._rejected_command(
                        command, current, "V2_IMU_UNAVAILABLE"
                    )
                imu_phase = str(self.imu.status().get("phase", "UNAVAILABLE"))
                if command.action in {"V2_PIVOT_LEFT", "V2_PIVOT_RIGHT"}:
                    if imu_phase != "READY":
                        self.safety.disarm("V2_PIVOT_INTERLOCK")
                        return 409, self._rejected_command(
                            command, current, "V2_PIVOT_INTERLOCK"
                        )
                elif command.action == "V2_PITCH_ADVANCE":
                    if imu_phase in {"PITCH_LIMIT_REACHED", "ROLL_LIMIT_REACHED"}:
                        command = MotorCommand(
                            command_id=command.command_id,
                            mission_id=command.mission_id,
                            sequence=command.sequence,
                            action="STOP",
                            left_speed=0.0,
                            right_speed=0.0,
                            issued_at=command.issued_at,
                            expires_at=command.expires_at,
                        )
                    elif imu_phase != "PITCH_GUARD":
                        self.safety.disarm("V2_PITCH_GUARD_INTERLOCK")
                        return 409, self._rejected_command(
                            command,
                            current,
                            "V2_PITCH_GUARD_INTERLOCK",
                        )
            ack = self.safety.apply(command, now=current)
        return (200 if ack.accepted else 409), self._ack_dict(ack)

    def stop(self, token: str, *, sequence: int = 0) -> tuple[int, dict[str, object]]:
        if not self._authorized(token):
            self.safety.disarm("UNAUTHORIZED")
            return self._unauthorized()
        now = datetime.now(timezone.utc)
        command = MotorCommand(
            command_id=f"stop-{sequence}",
            mission_id="safety-stop",
            sequence=sequence,
            action="STOP",
            left_speed=0.0,
            right_speed=0.0,
            issued_at=now,
            expires_at=now,
        )
        return 200, self._ack_dict(self.safety.apply(command, now=now))

    def set_emergency_stop(self, active: bool) -> None:
        self.safety.set_emergency_stop(active)

    def watchdog_tick(self, *, now: datetime | None = None) -> str | None:
        return self.safety.watchdog_tick(now=now)

    def _authorized(self, token: str) -> bool:
        return compare_digest(token, self._token)

    @staticmethod
    def _unauthorized() -> tuple[int, dict[str, object]]:
        return 401, {"ok": False, "reason": "UNAUTHORIZED"}

    @staticmethod
    def _parse_command(payload: dict[str, Any]) -> MotorCommand:
        issued_at = datetime.fromisoformat(str(payload["issuedAt"]).replace("Z", "+00:00"))
        expires_at = datetime.fromisoformat(str(payload["expiresAt"]).replace("Z", "+00:00"))
        if issued_at.tzinfo is None or expires_at.tzinfo is None:
            raise ValueError("timestamps must include timezone")
        return MotorCommand(
            command_id=str(payload["commandId"]),
            mission_id=str(payload["missionId"]),
            sequence=int(payload["sequence"]),
            action=str(payload["action"]),
            left_speed=float(payload["leftSpeed"]),
            right_speed=float(payload["rightSpeed"]),
            issued_at=issued_at,
            expires_at=expires_at,
        )

    @staticmethod
    def _ack_dict(ack: CommandAck) -> dict[str, object]:
        return {
            "commandId": ack.command_id,
            "sequence": ack.sequence,
            "accepted": ack.accepted,
            "reason": ack.reason,
            "appliedLeftSpeed": ack.applied_left_speed,
            "appliedRightSpeed": ack.applied_right_speed,
            "timestamp": ack.timestamp.isoformat(),
        }

    @staticmethod
    def _rejected_command(
        command: MotorCommand,
        now: datetime,
        reason: str,
    ) -> dict[str, object]:
        return {
            "commandId": command.command_id,
            "sequence": command.sequence,
            "accepted": False,
            "reason": reason,
            "appliedLeftSpeed": 0.0,
            "appliedRightSpeed": 0.0,
            "timestamp": now.isoformat(),
        }
