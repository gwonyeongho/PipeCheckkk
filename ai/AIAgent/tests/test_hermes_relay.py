from __future__ import annotations

import asyncio
import json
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
    assert relay.status().state == "COMPLETED"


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
        return "delivered"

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
        stopped = client.post("/api/hermes/stop")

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
    assert bridge.calls == [
        ("stop", "HERMES_VL_AWAITING_APPROVAL"),
        ("disarm", "HERMES_VL_AWAITING_APPROVAL"),
        ("disarm", "HERMES_DASHBOARD_STOP"),
    ]
