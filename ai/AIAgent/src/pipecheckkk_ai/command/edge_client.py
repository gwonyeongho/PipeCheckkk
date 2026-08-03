from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class HttpEdgeClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_s: float = 1.0,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("edge base URL must use http or https")
        if not token:
            raise ValueError("edge token must not be empty")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout_s = timeout_s
        self.opener = opener

    def health(self) -> dict[str, object]:
        return self._request("GET", "/health")

    def arm(self) -> dict[str, object]:
        return self._request("POST", "/arm", {})

    def heartbeat(self) -> dict[str, object]:
        return self._request("POST", "/heartbeat", {})

    def command(self, payload: dict[str, object]) -> dict[str, object]:
        return self._request("POST", "/command", payload)

    def stop(self, sequence: int) -> dict[str, object]:
        return self._request("POST", "/stop", {"sequence": sequence})

    def disarm(self) -> dict[str, object]:
        return self._request("POST", "/disarm", {})

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, object] | None = None,
    ) -> dict[str, object]:
        encoded = None if payload is None else json.dumps(payload).encode()
        request = Request(
            f"{self.base_url}{path}",
            data=encoded,
            headers={
                "Content-Type": "application/json",
                "X-Edge-Token": self.token,
            },
            method=method,
        )
        try:
            with self.opener(request, timeout=self.timeout_s) as response:
                parsed = json.loads(response.read())
        except HTTPError as error:
            try:
                body = json.loads(error.read())
                reason = body.get("reason", body)
            except Exception:
                reason = f"HTTP {error.code}"
            raise RuntimeError(f"Edge request rejected: {reason}") from error
        except (URLError, TimeoutError, OSError) as error:
            raise RuntimeError(f"Edge connection failed: {error}") from error
        if not isinstance(parsed, dict):
            raise RuntimeError("Edge response must be a JSON object")
        return parsed
