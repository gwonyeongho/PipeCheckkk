from __future__ import annotations

import hashlib
import hmac
import importlib.util
import os
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest


SCRIPT = Path(__file__).parents[1] / "scripts" / "vl_pilot.py"
SPEC = importlib.util.spec_from_file_location("vl_pilot", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
vl_pilot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(vl_pilot)


def test_turn_keeps_edge_heartbeat_alive_until_yaw_step_reached() -> None:
    class FakeEdge:
        def __init__(self) -> None:
            self.heartbeat_count = 0
            self.health_count = 0

        def health(self) -> dict[str, object]:
            self.health_count += 1
            phase = "READY" if self.health_count == 1 else (
                "PIVOT_YAW" if self.health_count < 4 else "YAW_STEP_REACHED"
            )
            return {
                "ok": True,
                "armed": True,
                "emergencyStop": False,
                "frontDistanceM": 0.84,
                "lastSequence": 0,
                "imu": {
                    "available": True,
                    "calibrated": True,
                    "phase": phase,
                    "valid": True,
                    "ageS": 0.01,
                    "pitchDeg": 0.0,
                    "rollDeg": 0.0,
                    "yawDeg": 10.0 if phase == "YAW_STEP_REACHED" else 4.0,
                    "yawTargetDeg": 10.0,
                },
            }

        def imu_yaw_step(self, direction: str) -> dict[str, object]:
            assert direction == "LEFT"
            return {"phase": "PIVOT_YAW", "yawTargetDeg": 10.0}

        def heartbeat(self) -> dict[str, object]:
            self.heartbeat_count += 1
            return {"armed": True}

        def stop(self, sequence: int) -> dict[str, object]:
            raise AssertionError(f"successful turn must not timeout-stop at sequence {sequence}")

    edge = FakeEdge()

    result = vl_pilot.do_turn(edge, SimpleNamespace(direction="LEFT", timeout=2.0))

    assert result == 0
    assert edge.heartbeat_count >= 2


def test_turn_heartbeat_cadence_is_independent_of_slow_health_poll() -> None:
    class FakeEdge:
        def __init__(self) -> None:
            self.health_count = 0
            self.heartbeat_count = 0
            self.three_heartbeats = threading.Event()

        def health(self) -> dict[str, object]:
            self.health_count += 1
            phase = "READY"
            if self.health_count > 1:
                self.three_heartbeats.wait(timeout=0.6)
                phase = "YAW_STEP_REACHED"
            return {
                "ok": True,
                "armed": True,
                "emergencyStop": False,
                "lastSequence": 0,
                "imu": {
                    "available": True,
                    "calibrated": True,
                    "phase": phase,
                    "valid": True,
                    "ageS": 0.01,
                    "pitchDeg": 0.0,
                    "rollDeg": 0.0,
                },
            }

        def imu_yaw_step(self, _direction: str) -> dict[str, object]:
            return {"phase": "PIVOT_YAW", "yawTargetDeg": 10.0}

        def heartbeat(self) -> dict[str, object]:
            self.heartbeat_count += 1
            if self.heartbeat_count >= 3:
                self.three_heartbeats.set()
            return {"armed": True}

        def stop(self, _sequence: int) -> dict[str, object]:
            return {"accepted": True}

    edge = FakeEdge()

    result = vl_pilot.do_turn(edge, SimpleNamespace(direction="LEFT", timeout=2.0))

    assert result == 0
    assert edge.three_heartbeats.is_set()


def test_resume_arms_without_recalibrating_existing_mission_reference() -> None:
    class FakeEdge:
        def __init__(self) -> None:
            self.calibrate_count = 0
            self.arm_count = 0

        def health(self) -> dict[str, object]:
            return {
                "ok": True,
                "armed": self.arm_count > 0,
                "emergencyStop": False,
                "frontDistanceM": 0.80,
                "lastSequence": 0,
                "imu": {
                    "available": True,
                    "calibrated": True,
                    "phase": "COMPLETED",
                    "valid": True,
                    "ageS": 0.01,
                    "pitchDeg": 2.0,
                    "rollDeg": 1.0,
                    "yawDeg": -26.0,
                },
            }

        def arm(self) -> dict[str, object]:
            self.arm_count += 1
            return {"armed": True}

        def imu_calibrate(self, _samples: int) -> dict[str, object]:
            self.calibrate_count += 1
            raise AssertionError("resume must preserve the inspection-start IMU reference")

    edge = FakeEdge()

    result = vl_pilot.do_resume(edge, SimpleNamespace())

    assert result == 0
    assert edge.arm_count == 1
    assert edge.calibrate_count == 0


def test_recover_does_not_automatically_rearm_watchdog_error() -> None:
    class FakeEdge:
        def __init__(self) -> None:
            self.arm_count = 0

        def health(self) -> dict[str, object]:
            return {
                "ok": True,
                "armed": False,
                "emergencyStop": False,
                "lastSequence": 7,
                "imu": {
                    "available": True,
                    "calibrated": True,
                    "phase": "ERROR",
                    "reason": "V2_LOCAL_COMMAND_REJECTED:EDGE_NOT_ARMED",
                    "valid": True,
                    "ageS": 0.01,
                    "pitchDeg": 14.0,
                    "rollDeg": -21.0,
                },
            }

        def arm(self) -> dict[str, object]:
            self.arm_count += 1
            return {"armed": True}

    edge = FakeEdge()

    try:
        vl_pilot.do_recover(edge, SimpleNamespace(timeout=2.0))
    except vl_pilot.PilotError as error:
        assert "manual" in str(error)
    else:
        raise AssertionError("watchdog recovery must require a manual re-arm")

    assert edge.arm_count == 0


def test_recovery_timeout_explicitly_stops_and_disarms() -> None:
    class FakeEdge:
        def __init__(self) -> None:
            self.stopped = []
            self.disarm_count = 0

        def health(self) -> dict[str, object]:
            return {"armed": True, "lastSequence": 4, "imu": {"phase": "READY"}}

        def heartbeat(self) -> dict[str, object]:
            return {"armed": True}

        def imu_recover(self) -> dict[str, object]:
            return {"phase": "PRIMARY_YAW"}

        def stop(self, sequence: int) -> dict[str, object]:
            self.stopped.append(sequence)
            return {"accepted": True}

        def disarm(self) -> dict[str, object]:
            self.disarm_count += 1
            return {"armed": False}

    edge = FakeEdge()

    with pytest.raises(vl_pilot.PilotError, match="did not complete"):
        vl_pilot.do_recover(edge, SimpleNamespace(timeout=0.0))

    assert edge.stopped == [5]
    assert edge.disarm_count == 1


def test_recovery_poll_exception_explicitly_stops_and_disarms(monkeypatch) -> None:
    class FakeEdge:
        def __init__(self) -> None:
            self.health_count = 0
            self.stopped = []
            self.disarm_count = 0

        def health(self) -> dict[str, object]:
            self.health_count += 1
            if self.health_count > 1:
                raise vl_pilot.PilotError("health poll failed")
            return {"armed": True, "lastSequence": 9, "imu": {"phase": "READY"}}

        def heartbeat(self) -> dict[str, object]:
            return {"armed": True}

        def imu_recover(self) -> dict[str, object]:
            return {"phase": "PRIMARY_YAW"}

        def stop(self, sequence: int) -> dict[str, object]:
            self.stopped.append(sequence)
            return {"accepted": True}

        def disarm(self) -> dict[str, object]:
            self.disarm_count += 1
            return {"armed": False}

    edge = FakeEdge()
    monkeypatch.setattr(vl_pilot.time, "sleep", lambda _seconds: None)

    with pytest.raises(vl_pilot.PilotError, match="health poll failed"):
        vl_pilot.do_recover(edge, SimpleNamespace(timeout=1.0))

    assert edge.stopped == [10]
    assert edge.disarm_count == 1


def test_recovery_heartbeat_cadence_is_independent_of_slow_health_poll() -> None:
    class FakeEdge:
        def __init__(self) -> None:
            self.health_count = 0
            self.heartbeat_count = 0
            self.three_heartbeats = threading.Event()

        def health(self) -> dict[str, object]:
            self.health_count += 1
            phase = "READY"
            if self.health_count > 1:
                self.three_heartbeats.wait(timeout=0.6)
                phase = "COMPLETED"
            return {
                "armed": True,
                "lastSequence": 2,
                "imu": {"phase": phase},
            }

        def heartbeat(self) -> dict[str, object]:
            self.heartbeat_count += 1
            if self.heartbeat_count >= 3:
                self.three_heartbeats.set()
            return {"armed": True}

        def imu_recover(self) -> dict[str, object]:
            return {"phase": "PRIMARY_YAW"}

        def stop(self, _sequence: int) -> dict[str, object]:
            return {"accepted": True}

        def disarm(self) -> dict[str, object]:
            return {"armed": False}

    edge = FakeEdge()

    result = vl_pilot.do_recover(edge, SimpleNamespace(timeout=2.0))

    assert result == 0
    assert edge.three_heartbeats.is_set()


def test_recover_path_sends_one_start_then_only_polls_without_heartbeat(monkeypatch) -> None:
    class FakeEdge:
        def __init__(self) -> None:
            self.start_count = 0
            self.health_count = 0
            self.heartbeat_count = 0
            self.stop_count = 0
            self.disarm_count = 0

        def recover_path(self, deadline_s: float) -> dict[str, object]:
            self.start_count += 1
            assert deadline_s == 45.0
            return {"phase": "PRIMARY_YAW", "localOperation": "RECOVER_PATH"}

        def health(self) -> dict[str, object]:
            self.health_count += 1
            phase = "ROLL_RECOVERY" if self.health_count == 1 else "COMPLETED"
            return {
                "armed": phase != "COMPLETED",
                "imu": {"phase": phase, "reason": "V2_POSE_RECOVERED"},
            }

        def heartbeat(self):
            self.heartbeat_count += 1
            raise AssertionError("recover-path must never heartbeat")

        def stop(self, _sequence):
            self.stop_count += 1

        def disarm(self):
            self.disarm_count += 1

    edge = FakeEdge()
    monkeypatch.setattr(vl_pilot.time, "sleep", lambda _seconds: None)

    result = vl_pilot.do_recover_path(edge, SimpleNamespace(timeout=45.0))

    assert result == 0
    assert edge.start_count == 1
    assert edge.health_count == 2
    assert edge.heartbeat_count == 0
    assert edge.stop_count == 0
    assert edge.disarm_count == 0


def test_recover_path_client_poll_failure_does_not_drive_or_retry(monkeypatch) -> None:
    class FakeEdge:
        def __init__(self) -> None:
            self.start_count = 0

        def recover_path(self, _deadline_s):
            self.start_count += 1
            return {"phase": "PRIMARY_YAW", "localOperation": "RECOVER_PATH"}

        def health(self):
            raise vl_pilot.PilotError("poll disconnected")

        def heartbeat(self):
            raise AssertionError("must not heartbeat")

        def stop(self, _sequence):
            raise AssertionError("Pi-local operation owns fail-closed stop")

        def disarm(self):
            raise AssertionError("Pi-local operation owns fail-closed disarm")

    edge = FakeEdge()
    monkeypatch.setattr(vl_pilot.time, "sleep", lambda _seconds: None)

    with pytest.raises(vl_pilot.PilotError, match="poll disconnected"):
        vl_pilot.do_recover_path(edge, SimpleNamespace(timeout=30.0))

    assert edge.start_count == 1


def test_reference_export_captures_completed_relative_pose_for_old_service(tmp_path) -> None:
    class FakeEdge:
        token = "export-secret"

        def health(self):
            return {
                "ok": True,
                "armed": False,
                "imu": {
                    "available": True,
                    "calibrated": True,
                    "phase": "COMPLETED",
                    "valid": True,
                    "ageS": 0.01,
                    "yawDeg": 2.9,
                    "rollDeg": -4.9,
                    "pitchDeg": 15.0,
                },
            }

    target = tmp_path / "reference-transfer.json"
    assert vl_pilot.do_export_reference(FakeEdge(), SimpleNamespace(out=str(target))) == 0

    state = vl_pilot.json.loads(target.read_text())
    assert state["version"] == 1
    assert state["phase"] == "COMPLETED"
    assert state["relativeYawDeg"] == pytest.approx(2.9)
    assert state["relativeRollDeg"] == pytest.approx(-4.9)
    assert state["relativePitchDeg"] == pytest.approx(15.0)
    unsigned = {key: value for key, value in state.items() if key != "authTag"}
    canonical = vl_pilot.json.dumps(
        unsigned, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    expected_tag = hmac.new(b"export-secret", canonical, hashlib.sha256).hexdigest()
    assert hmac.compare_digest(state["authTag"], expected_tag)
    assert target.stat().st_mode & 0o777 == 0o600


def test_reference_restore_deletes_one_shot_file_only_after_verified_success(tmp_path) -> None:
    class FakeEdge:
        def imu_restore_reference(self, state):
            assert state["nonce"] == "checkpoint-12"
            return {"phase": "COMPLETED", "referenceRestored": True}

        def health(self):
            return {
                "armed": False,
                "imu": {
                    "phase": "COMPLETED",
                    "referenceRestored": True,
                    "yawDeg": 2.9,
                    "rollDeg": -4.9,
                    "pitchDeg": 15.0,
                },
            }

    target = tmp_path / "reference-transfer.json"
    target.write_text(vl_pilot.json.dumps({"version": 1, "nonce": "checkpoint-12"}))
    target.chmod(0o600)

    assert vl_pilot.do_restore_reference(FakeEdge(), SimpleNamespace(file=str(target))) == 0
    assert not target.exists()


@pytest.mark.parametrize("mode", [0o644, 0o400, 0o660])
def test_reference_restore_rejects_transfer_with_wrong_mode(tmp_path, mode) -> None:
    target = tmp_path / "reference-transfer.json"
    target.write_text("{}")
    target.chmod(mode)

    with pytest.raises(vl_pilot.PilotError, match="mode 0600"):
        vl_pilot.do_restore_reference(object(), SimpleNamespace(file=str(target)))

    assert target.exists()


def test_reference_restore_rejects_transfer_owned_by_another_uid(tmp_path, monkeypatch) -> None:
    target = tmp_path / "reference-transfer.json"
    target.write_text("{}")
    target.chmod(0o600)
    monkeypatch.setattr(vl_pilot.os, "getuid", lambda: os.stat(target).st_uid + 1)

    with pytest.raises(vl_pilot.PilotError, match="current uid"):
        vl_pilot.do_restore_reference(object(), SimpleNamespace(file=str(target)))

    assert target.exists()


def test_reference_restore_rejects_symlink(tmp_path) -> None:
    real = tmp_path / "real.json"
    real.write_text("{}")
    real.chmod(0o600)
    target = tmp_path / "reference-transfer.json"
    target.symlink_to(real)

    with pytest.raises(vl_pilot.PilotError, match="cannot read reference transfer"):
        vl_pilot.do_restore_reference(object(), SimpleNamespace(file=str(target)))

    assert target.is_symlink()
    assert real.exists()


def test_reference_restore_rejects_non_regular_file(tmp_path) -> None:
    target = tmp_path / "reference-transfer.json"
    target.mkdir(mode=0o600)

    with pytest.raises(vl_pilot.PilotError, match="regular file"):
        vl_pilot.do_restore_reference(object(), SimpleNamespace(file=str(target)))

    assert target.is_dir()


def test_reference_restore_rejects_inode_swap_without_deleting_replacement(tmp_path) -> None:
    target = tmp_path / "reference-transfer.json"
    target.write_text(vl_pilot.json.dumps({"version": 1, "nonce": "checkpoint-12"}))
    target.chmod(0o600)

    class SwappingEdge:
        def imu_restore_reference(self, _state):
            target.unlink()
            target.write_text("replacement")
            target.chmod(0o600)
            return {"phase": "COMPLETED", "referenceRestored": True}

        def health(self):
            return {
                "armed": False,
                "imu": {"phase": "COMPLETED", "referenceRestored": True},
            }

    with pytest.raises(vl_pilot.PilotError, match="changed during restore"):
        vl_pilot.do_restore_reference(SwappingEdge(), SimpleNamespace(file=str(target)))

    assert target.read_text() == "replacement"


def test_yaw_scan_360_sends_one_start_then_polls_without_heartbeat(monkeypatch) -> None:
    class FakeEdge:
        def __init__(self):
            self.start_count = 0
            self.health_count = 0
            self.heartbeat_count = 0

        def yaw_scan_360(self, deadline_s):
            self.start_count += 1
            assert deadline_s == 45.0
            return {"phase": "YAW_SCAN_360", "localOperation": "YAW_SCAN_360"}

        def health(self):
            self.health_count += 1
            if self.health_count == 1:
                return {
                    "armed": True,
                    "imu": {
                        "phase": "YAW_SCAN_360",
                        "scanAccumulatedClockwiseDeg": 180.0,
                    },
                }
            return {
                "armed": False,
                "lease": None,
                "imu": {
                    "phase": "COMPLETED",
                    "reason": "V2_YAW_SCAN_360_COMPLETED",
                    "localOperation": None,
                    "scanAccumulatedClockwiseDeg": 359.0,
                    "yawDeg": 1.0,
                },
            }

        def heartbeat(self):
            self.heartbeat_count += 1
            raise AssertionError("yaw scan must not heartbeat")

    edge = FakeEdge()
    monkeypatch.setattr(vl_pilot.time, "sleep", lambda _seconds: None)

    result = vl_pilot.do_yaw_scan_360(edge, SimpleNamespace(timeout=45.0))

    assert result == 0
    assert edge.start_count == 1
    assert edge.health_count == 2
    assert edge.heartbeat_count == 0


@pytest.mark.parametrize(
    ("location", "field", "invalid"),
    [
        ("health", "armed", True),
        ("health", "armed", 0),
        ("health", "lease", {"owner": "stale"}),
        ("imu", "localOperation", "YAW_SCAN_360"),
        ("imu", "reason", "WRONG_REASON"),
        ("imu", "yawDeg", None),
        ("imu", "yawDeg", True),
        ("imu", "yawDeg", "0"),
        ("imu", "yawDeg", float("nan")),
        ("imu", "yawDeg", float("inf")),
        ("imu", "yawDeg", 3.01),
        ("imu", "scanAccumulatedClockwiseDeg", True),
        ("imu", "scanAccumulatedClockwiseDeg", float("nan")),
        ("imu", "scanAccumulatedClockwiseDeg", float("inf")),
        ("imu", "scanAccumulatedClockwiseDeg", 356.99),
    ],
)
def test_yaw_scan_360_rejects_unverified_terminal_state(
    monkeypatch, location, field, invalid
) -> None:
    terminal = {
        "armed": False,
        "lease": None,
        "imu": {
            "phase": "COMPLETED",
            "reason": "V2_YAW_SCAN_360_COMPLETED",
            "localOperation": None,
            "scanAccumulatedClockwiseDeg": 357.0,
            "yawDeg": -3.0,
        },
    }
    if location == "health":
        terminal[field] = invalid
    else:
        terminal["imu"][field] = invalid

    class FakeEdge:
        def yaw_scan_360(self, _deadline_s):
            return {"phase": "YAW_SCAN_360", "localOperation": "YAW_SCAN_360"}

        def health(self):
            return terminal

    monkeypatch.setattr(vl_pilot.time, "sleep", lambda _seconds: None)

    with pytest.raises(vl_pilot.PilotError, match="terminal state failed"):
        vl_pilot.do_yaw_scan_360(FakeEdge(), SimpleNamespace(timeout=45.0))
