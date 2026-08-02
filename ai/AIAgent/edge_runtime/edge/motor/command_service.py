from __future__ import annotations

from datetime import datetime, timezone
from hmac import compare_digest
from typing import Any

from edge.motor.local_safety import CommandAck, LocalSafetySupervisor, MotorCommand


class EdgeCommandService:
    def __init__(self, safety: LocalSafetySupervisor, *, token: str) -> None:
        if not token:
            raise ValueError("edge command token must not be empty")
        self.safety = safety
        self._token = token

    def health(self) -> dict[str, object]:
        return {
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
