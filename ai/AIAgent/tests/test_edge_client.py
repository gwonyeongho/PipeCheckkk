import json
from urllib.error import HTTPError

import pytest

from pipecheckkk_ai.command.edge_client import HttpEdgeClient


class FakeResponse:
    def __init__(self, payload: dict[str, object], status: int = 200) -> None:
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return json.dumps(self.payload).encode()

    def close(self) -> None:
        return None


class RecordingOpener:
    def __init__(self) -> None:
        self.requests = []
        self.responses = [
            FakeResponse({"ok": True}),
            FakeResponse({"armed": True, "reason": "ARMED"}),
            FakeResponse({"ok": True, "armed": True}),
        ]

    def __call__(self, request, timeout: float):
        assert timeout == 1.0
        self.requests.append(request)
        return self.responses.pop(0)


def test_http_edge_client_sends_token_and_json_contract() -> None:
    opener = RecordingOpener()
    client = HttpEdgeClient("http://192.168.100.246:8765", "secret", opener=opener)

    assert client.health() == {"ok": True}
    assert client.arm()["armed"] is True
    assert client.heartbeat()["armed"] is True

    assert opener.requests[0].full_url.endswith("/health")
    assert opener.requests[1].get_header("X-edge-token") == "secret"
    assert opener.requests[1].method == "POST"
    assert json.loads(opener.requests[1].data) == {}


def test_http_edge_client_surfaces_edge_rejection() -> None:
    def reject(request, timeout: float):
        raise HTTPError(
            request.full_url,
            409,
            "Conflict",
            {},
            FakeResponse({"accepted": False, "reason": "COMMAND_EXPIRED"}),
        )

    client = HttpEdgeClient("http://edge:8765", "secret", opener=reject)

    with pytest.raises(RuntimeError, match="COMMAND_EXPIRED"):
        client.command({"commandId": "cmd-1"})
