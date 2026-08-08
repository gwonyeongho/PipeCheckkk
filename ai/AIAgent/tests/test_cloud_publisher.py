from __future__ import annotations

import asyncio
import json

import pytest

from pipecheckkk_ai.cloud_publisher import CloudTelemetryPublisher


def test_detection_retry_reuses_the_uploaded_source_frame() -> None:
    calls: list[str] = []
    detection_attempts = 0

    def transport(
        _method: str,
        url: str,
        _body: bytes,
        _content_type: str,
        _headers: dict[str, str],
    ) -> bytes | None:
        nonlocal detection_attempts
        calls.append(url)
        if url.endswith('/api/media/captures'):
            return b'{"snapshot_path":"/media/defects/pending.jpg"}'
        if url.endswith('/api/sessions/17/detections'):
            detection_attempts += 1
            if detection_attempts == 1:
                raise RuntimeError('temporary detection write failure')
        return None

    publisher = CloudTelemetryPublisher(
        base_url="https://i15c102.p.ssafy.io",
        publish_key="test-publish-key",
        transport=transport,
    )
    kwargs = {
        "session_id": 17,
        "operation_id": "operation-17",
        "event_id": "yolo-pending",
        "detections": [{"label": "defect", "confidence": 0.8, "bbox": [1, 2, 10, 20]}],
    }
    with pytest.raises(RuntimeError, match='temporary detection write failure'):
        asyncio.run(publisher.upload_detections(b"jpeg", **kwargs))
    asyncio.run(publisher.upload_detections(b"jpeg", **kwargs))

    assert sum(url.endswith('/api/media/captures') for url in calls) == 1
    assert sum(url.endswith('/api/sessions/17/detections') for url in calls) == 2


def test_cloud_publisher_uploads_yolo_detections_as_cloud_defects() -> None:
    calls: list[tuple[str, str, bytes, str, dict[str, str]]] = []

    def transport(
        method: str,
        url: str,
        body: bytes,
        content_type: str,
        headers: dict[str, str],
    ) -> bytes | None:
        calls.append((method, url, body, content_type, headers))
        if url.endswith('/api/media/captures'):
            return b'{"snapshot_path":"/media/defects/source.jpg"}'
        return None

    publisher = CloudTelemetryPublisher(
        base_url="https://i15c102.p.ssafy.io",
        publish_key="test-publish-key",
        transport=transport,
    )
    asyncio.run(publisher.upload_detections(
        b"\xff\xd8source\xff\xd9",
        session_id=17,
        operation_id="operation-17",
        event_id="yolo-abc123",
        detections=[
            {"label": "defect", "confidence": 0.91, "bbox": [10, 20, 50, 70], "mask": [[1, 2]]},
            {"label": "damage", "confidence": 0.72, "bbox": [100, 120, 180, 210]},
            {"label": "CRACK", "confidence": 0.81, "bbox": [1, 2, 3, 4]},
            {"label": "SURFACE_DAMAGE", "confidence": 0.82, "bbox": [5, 6, 7, 8]},
            {"label": "BLOCKAGE", "confidence": 0.83, "bbox": [9, 10, 11, 12]},
            {"label": "DEBRIS", "confidence": 0.84, "bbox": [13, 14, 15, 16]},
            {"label": "ROOT", "confidence": 0.85, "bbox": [17, 18, 19, 20]},
            {"label": "class_1", "confidence": 0.71, "bbox": [21, 22, 23, 24]},
        ],
        approx_position_m=1.25,
    ))

    assert [call[1] for call in calls] == [
        "https://i15c102.p.ssafy.io/api/media/captures",
        "https://i15c102.p.ssafy.io/api/sessions/17/detections",
    ]
    assert calls[0][3].startswith("multipart/form-data; boundary=")
    payload = json.loads(calls[1][2])
    assert payload["snapshot_path"] == "/media/defects/source.jpg"
    assert payload["operation_id"] == "operation-17"
    assert payload["event_id"] == "yolo-abc123"
    assert payload["approx_position_m"] == 1.25
    assert payload["detections"] == [
        {"defect_type": "CRACK", "confidence": 0.91, "bbox": {"x1": 10.0, "y1": 20.0, "x2": 50.0, "y2": 70.0}},
        {"defect_type": "SURFACE_DAMAGE", "confidence": 0.72, "bbox": {"x1": 100.0, "y1": 120.0, "x2": 180.0, "y2": 210.0}},
        {"defect_type": "CRACK", "confidence": 0.81, "bbox": {"x1": 1.0, "y1": 2.0, "x2": 3.0, "y2": 4.0}},
        {"defect_type": "SURFACE_DAMAGE", "confidence": 0.82, "bbox": {"x1": 5.0, "y1": 6.0, "x2": 7.0, "y2": 8.0}},
        {"defect_type": "BLOCKAGE", "confidence": 0.83, "bbox": {"x1": 9.0, "y1": 10.0, "x2": 11.0, "y2": 12.0}},
        {"defect_type": "DEBRIS", "confidence": 0.84, "bbox": {"x1": 13.0, "y1": 14.0, "x2": 15.0, "y2": 16.0}},
        {"defect_type": "ROOT", "confidence": 0.85, "bbox": {"x1": 17.0, "y1": 18.0, "x2": 19.0, "y2": 20.0}},
        {"defect_type": "OTHER", "confidence": 0.71, "bbox": {"x1": 21.0, "y1": 22.0, "x2": 23.0, "y2": 24.0}},
    ]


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
