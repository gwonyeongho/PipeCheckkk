from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import pipecheckkk_ai.hermes_relay as hermes_relay_module
from pipecheckkk_ai.api import create_app
from pipecheckkk_ai.hermes_relay import HermesInspectionRelay, run_hermes_discord_webhook


@pytest.mark.asyncio
async def test_relay_sends_only_valid_vl_context_to_discord_webhook() -> None:
    received: list[dict[str, object]] = []
    release = asyncio.Event()

    async def runner(payload: dict[str, object]) -> str:
        received.append(payload)
        await release.wait()
        return "delivered"

    relay = HermesInspectionRelay(runner=runner)
    payload = {
        "image_path": "/tmp/frame.jpg",
        "edge_status": {"armed": False, "frontDistanceM": 0.42},
    }
    await relay.start(payload)
    await asyncio.sleep(0)

    assert received == [payload]
    assert relay.status().state == "RUNNING"
    assert relay.status().command == "점검시작"
    assert "Discord" in relay.status().message

    release.set()
    await relay.wait()
    assert relay.status().state == "RUNNING"
    assert relay.status().command == "점검시작"
    assert relay.status().ended_at is None

    completed = relay.complete()
    assert completed.state == "IDLE"
    assert completed.command is None
    assert completed.ended_at is not None

    restarted = await relay.start(payload)
    assert restarted.state == "RUNNING"
    stopped = await relay.stop()
    assert stopped.state == "IDLE"
    assert stopped.command is None


@pytest.mark.asyncio
async def test_webhook_runner_uses_hermes_test_without_gui_or_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, ...]] = []

    class FakeProcess:
        returncode = 0

        async def communicate(self):
            return b"delivered", b""

        def kill(self) -> None:
            raise AssertionError("successful webhook must not be killed")

        async def wait(self) -> int:
            return 0

    async def fake_create_subprocess_exec(*args: str, **_kwargs: object):
        calls.append(args)
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)
    monkeypatch.setattr(
        hermes_relay_module.shutil,
        "which",
        lambda name: "/opt/hermes" if name == "hermes" else None,
    )
    payload = {"image_path": "/tmp/frame.jpg", "edge_status": {"armed": False}}

    result = await run_hermes_discord_webhook(payload, timeout_s=1)

    assert result == "delivered"
    assert calls == [
        (
            "/opt/hermes",
            "webhook",
            "test",
            "pipecheckkk-vl",
            "--payload",
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )
    ]
    assert all("gnome-terminal" not in call and "tmux" not in call for call in calls)


def test_hermes_start_api_captures_frame_and_edge_status_then_stop_disarms(
    tmp_path: Path,
) -> None:
    received: list[dict[str, object]] = []

    async def runner(payload: dict[str, object]) -> str:
        received.append(payload)
        await asyncio.Event().wait()
        return "unreachable"

    class FakeBridge:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str]] = []
            self.status = SimpleNamespace(armed=True)

        def health(self) -> dict[str, object]:
            return {
                "ok": True,
                "armed": self.status.armed,
                "frontDistanceM": 0.42,
                "imu": {"valid": True, "yawDeg": 1.0, "rollDeg": 2.0, "pitchDeg": 3.0},
            }

        def hold_stop(self, reason: str) -> None:
            self.calls.append(("stop", reason))

        def stop_and_disarm(self, reason: str) -> None:
            self.calls.append(("disarm", reason))
            self.status.armed = False

    bridge = FakeBridge()
    relay = HermesInspectionRelay(runner=runner)
    application = create_app(
        command_bridge=bridge,  # type: ignore[arg-type]
        hermes_relay=relay,
        snapshot_fetcher=lambda _url: b"real-jpeg-bytes",
        vl_snapshot_dir=tmp_path,
    )
    with TestClient(application) as client:
        started = client.post(
            "/api/hermes/start",
            json={
                "area": "광주광역시 광산구 구간1",
                "session_id": 17,
                "operation_id": "operation-17",
            },
        )
        started_context = dict(application.state.inspection_context)
        decision = client.post(
            "/api/hermes/stage",
            json={
                "analysis": "기록1 단계 판단과 현재 영상이 일치합니다.",
                "action": "TURN_LEFT 10도",
                "step": 1,
            },
        )
        logs = client.get("/api/logs")
        duplicate = client.post(
            "/api/hermes/start",
            json={
                "area": "광주광역시 광산구 구간1",
                "session_id": 17,
                "operation_id": "operation-17",
            },
        )
        mission_after_start = application.state.agent.snapshot.state.value
        stopped = client.post("/api/hermes/stop")
        mission_after_stop = application.state.agent.snapshot.state.value

    assert started_context == {
        "area": "광주광역시 광산구 구간1",
        "session_id": 17,
        "operation_id": "operation-17",
    }
    assert application.state.inspection_context == {
        "area": None,
        "session_id": None,
        "operation_id": None,
    }

    assert started.status_code == 202
    assert started.json()["command"] == "점검시작"
    assert mission_after_start == "RUNNING"
    assert mission_after_stop == "IDLE"
    assert duplicate.status_code == 409
    assert decision.status_code == 202
    assert decision.json()["accepted"] is True
    assert [event["message"] for event in logs.json()][-1:] == [
        "이미지 분석 : 기록1 단계 판단과 현재 영상이 일치합니다.\n"
        "대처 동작 : TURN_LEFT 10도",
    ]
    assert len(received) == 1
    image_path = Path(str(received[0]["image_path"]))
    assert image_path.parent == tmp_path
    assert image_path.read_bytes() == b"real-jpeg-bytes"
    assert received[0]["edge_status"] == {
        "ok": True,
        "armed": False,
        "frontDistanceM": 0.42,
        "imu": {"valid": True, "yawDeg": 1.0, "rollDeg": 2.0, "pitchDeg": 3.0},
    }
    assert stopped.status_code == 200
    assert stopped.json()["state"] == "IDLE"
    assert stopped.json()["command"] is None
    assert bridge.calls == [
        ("stop", "HERMES_VL_AWAITING_APPROVAL"),
        ("disarm", "HERMES_VL_AWAITING_APPROVAL"),
        ("disarm", "HERMES_VL_AWAITING_APPROVAL"),
        ("disarm", "HERMES_DASHBOARD_STOP"),
    ]


def test_hermes_complete_callback_sets_relay_and_mission_idle(tmp_path: Path) -> None:
    async def runner(_payload: dict[str, object]) -> str:
        return "accepted"

    application = create_app(
        hermes_relay=HermesInspectionRelay(runner=runner),
        snapshot_fetcher=lambda _url: b"real-jpeg-bytes",
        vl_snapshot_dir=tmp_path,
    )
    with TestClient(application) as client:
        started = client.post(
            "/api/hermes/start",
            json={
                "area": "완료 콜백 시험",
                "session_id": 18,
                "operation_id": "operation-18",
            },
        )
        completed = client.post(
            "/api/hermes/complete",
            json={"operation_id": "operation-18", "message": "STOP_DISARMED"},
        )

    assert started.status_code == 202
    assert completed.status_code == 200
    assert completed.json()["state"] == "IDLE"
    assert application.state.agent.snapshot.state.value == "IDLE"


def test_blockage_publish_failure_never_changes_running_state(tmp_path: Path) -> None:
    class FailingCloudPublisher:
        def __init__(self) -> None:
            self.blockage_calls: list[bytes] = []

        async def upload_blockage(self, frame: bytes, **_kwargs: object) -> None:
            self.blockage_calls.append(frame)
            raise RuntimeError("cloud unavailable")

        async def upload_telemetry(self, _payload: dict[str, object]) -> None:
            return None

        async def upload_log(self, *_args: object, **_kwargs: object) -> None:
            return None

        async def upload_live_frame(self, _frame: bytes) -> None:
            return None

        async def upload_frame(self, _frame: bytes, **_kwargs: object) -> None:
            return None

    class UnavailableYolo:
        def get_status(self):
            return SimpleNamespace(available=False, loaded=False, message="unavailable")

    async def runner(_payload: dict[str, object]) -> str:
        await asyncio.Event().wait()
        return "unreachable"

    publisher = FailingCloudPublisher()
    application = create_app(
        hermes_relay=HermesInspectionRelay(runner=runner),
        snapshot_fetcher=lambda _url: b"original-blockage-jpeg",
        vl_snapshot_dir=tmp_path,
        yolo_detector=UnavailableYolo(),  # type: ignore[arg-type]
        cloud_publisher=publisher,  # type: ignore[arg-type]
    )

    with TestClient(application) as client:
        assert client.post(
            "/api/hermes/start",
            json={"area": "구간1", "session_id": 185, "operation_id": "operation-185"},
        ).status_code == 202
        stage = client.post(
            "/api/hermes/stage",
            json={
                "analysis": "전방 막힘을 확인",
                "action": "BLOCKAGE를 전송한 뒤 TEMP_IMU yaw 대비 180°까지 연속 회전",
                "step": 20,
            },
        )
        time.sleep(0.05)

        assert stage.status_code == 202
        assert publisher.blockage_calls == [b"original-blockage-jpeg"]
        assert client.get("/api/hermes/status").json()["state"] == "RUNNING"
        assert client.get("/api/mission").json()["state"] == "RUNNING"
        client.post("/api/hermes/stop")
