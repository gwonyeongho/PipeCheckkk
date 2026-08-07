from __future__ import annotations

import asyncio
import json

from pipecheckkk_ai.cloud_publisher import CloudTelemetryPublisher


def test_cloud_publisher_sends_state_frame_and_session_log_without_control_commands() -> None:
    calls: list[tuple[str, str, bytes, str, dict[str, str]]] = []

    def transport(
        method: str,
        url: str,
        body: bytes,
        content_type: str,
        headers: dict[str, str],
    ) -> None:
        calls.append((method, url, body, content_type, headers))

    publisher = CloudTelemetryPublisher(
        base_url="https://i15c102.p.ssafy.io",
        publish_key="test-publish-key",
        transport=transport,
    )

    asyncio.run(publisher.upload_telemetry({"agent_id": "laptop-4070", "hermes": {"state": "RUNNING"}}))
    asyncio.run(publisher.upload_live_frame(b"\xff\xd8live-frame\xff\xd9"))
    asyncio.run(
        publisher.upload_frame(
            b"\xff\xd8frame\xff\xd9",
            session_id=17,
            operation_id="operation-17",
        )
    )
    asyncio.run(
        publisher.upload_log(
            17,
            {
                "command_source": "Hermes VL",
                "agent_state": "RUNNING",
                "note": "이미지 분석 전달",
            },
        )
    )

    assert [call[1] for call in calls] == [
        "https://i15c102.p.ssafy.io/api/agent/telemetry",
        "https://i15c102.p.ssafy.io/api/agent/live-frame",
        "https://i15c102.p.ssafy.io/api/agent/yolo-frame",
        "https://i15c102.p.ssafy.io/api/sessions/17/drive-logs",
    ]
    assert all("command" not in call[1] for call in calls)
    assert json.loads(calls[0][2])["hermes"]["state"] == "RUNNING"
    assert calls[2][3] == "image/jpeg"
    assert calls[2][4]["X-Inspection-Session-ID"] == "17"
    assert calls[2][4]["X-Inspection-Operation-ID"] == "operation-17"
    assert all(call[4]["X-Agent-Publish-Key"] == "test-publish-key" for call in calls)
