from datetime import datetime, timedelta, timezone

from edge.motor.command_service import EdgeCommandService
from edge.motor.local_safety import LocalSafetySupervisor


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


def payload(now: datetime, sequence: int = 1) -> dict[str, object]:
    return {
        "commandId": f"cmd-{sequence}",
        "missionId": "mission-1",
        "sequence": sequence,
        "action": "FOLLOW_PIPE",
        "leftSpeed": 0.12,
        "rightSpeed": 0.10,
        "issuedAt": now.isoformat(),
        "expiresAt": (now + timedelta(milliseconds=300)).isoformat(),
    }


def test_authenticated_arm_heartbeat_command_and_ack_flow() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    service = EdgeCommandService(LocalSafetySupervisor(motor), token="secret")

    assert service.arm("wrong")[0] == 401
    assert service.arm("secret") == (200, {"armed": True, "reason": "ARMED"})
    assert service.heartbeat("secret", now=now)[0] == 200

    status, ack = service.command("secret", payload(now), now=now)

    assert status == 200
    assert ack["accepted"] is True
    assert ack["commandId"] == "cmd-1"
    assert ack["sequence"] == 1
    assert ack["appliedLeftSpeed"] == 0.12
    assert motor.applied == [(0.12, 0.10)]


def test_malformed_command_and_bad_token_fail_closed() -> None:
    now = datetime(2026, 7, 23, tzinfo=timezone.utc)
    motor = RecordingMotor()
    service = EdgeCommandService(LocalSafetySupervisor(motor), token="secret")
    service.arm("secret")
    service.heartbeat("secret", now=now)

    unauthorized = service.command("wrong", payload(now), now=now)
    malformed = service.command("secret", {"action": "FOLLOW_PIPE"}, now=now)

    assert unauthorized[0] == 401
    assert malformed[0] == 400
    assert malformed[1]["accepted"] is False
    assert malformed[1]["reason"] == "MALFORMED_COMMAND"
    assert motor.stop_count >= 3


def test_disarm_and_emergency_stop_are_visible_in_health() -> None:
    motor = RecordingMotor()
    safety = LocalSafetySupervisor(motor)
    service = EdgeCommandService(safety, token="secret")

    service.arm("secret")
    assert service.disarm("secret") == (200, {"armed": False, "reason": "DISARMED"})
    service.set_emergency_stop(True)
    health = service.health()

    assert health["ok"] is True
    assert health["armed"] is False
    assert health["emergencyStop"] is True
    assert health["controlMode"] == "real-motor"
    assert health["maxSpeed"] == 0.90
    assert health["frontDistanceM"] is None
    assert health["ultrasonicStopM"] == 0.0
