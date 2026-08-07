"""Non-blocking outbound publishing from the laptop Agent to the EC2 dashboard API."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from urllib.request import Request, urlopen

Transport = Callable[[str, str, bytes, str, dict[str, str]], None]


def _http_transport(
    method: str,
    url: str,
    body: bytes,
    content_type: str,
    headers: dict[str, str],
) -> None:
    request = Request(
        url,
        data=body,
        method=method,
        headers={"Content-Type": content_type, **headers},
    )
    with urlopen(request, timeout=5) as response:  # noqa: S310 - configured project EC2 URL
        if not 200 <= response.status < 300:
            raise RuntimeError(f"cloud publish failed: HTTP {response.status}")


class CloudTelemetryPublisher:
    def __init__(
        self,
        *,
        base_url: str,
        publish_key: str,
        transport: Transport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("cloud API URL must use HTTP or HTTPS")
        if not publish_key:
            raise ValueError("cloud Agent publish key is required")
        self._headers = {"X-Agent-Publish-Key": publish_key}
        self._transport = transport or _http_transport

    async def _send_json(self, method: str, path: str, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        await asyncio.to_thread(
            self._transport,
            method,
            f"{self.base_url}{path}",
            body,
            "application/json",
            self._headers,
        )

    async def upload_telemetry(self, payload: dict[str, object]) -> None:
        await self._send_json("PUT", "/api/agent/telemetry", payload)

    async def upload_live_frame(self, frame: bytes) -> None:
        await asyncio.to_thread(
            self._transport,
            "PUT",
            f"{self.base_url}/api/agent/live-frame",
            frame,
            "image/jpeg",
            dict(self._headers),
        )

    async def upload_frame(
        self,
        frame: bytes,
        *,
        session_id: int,
        operation_id: str,
    ) -> None:
        headers = dict(self._headers)
        if session_id <= 0 or not operation_id:
            raise ValueError("frame upload requires an active inspection identity")
        headers["X-Inspection-Session-ID"] = str(session_id)
        headers["X-Inspection-Operation-ID"] = operation_id
        await asyncio.to_thread(
            self._transport,
            "PUT",
            f"{self.base_url}/api/agent/yolo-frame",
            frame,
            "image/jpeg",
            headers,
        )

    async def upload_log(self, session_id: int, payload: dict[str, object]) -> None:
        await self._send_json(
            "POST",
            f"/api/sessions/{session_id}/drive-logs",
            payload,
        )
