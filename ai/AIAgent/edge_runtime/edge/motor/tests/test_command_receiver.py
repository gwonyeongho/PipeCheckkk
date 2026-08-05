import json
from datetime import datetime, timedelta, timezone
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from edge.motor.command_receiver import create_server
from edge.motor.command_service import EdgeCommandService
from edge.motor.local_safety import LocalSafetySupervisor
from edge.motor.server import motor_network_config


class RecordingMotor:
    def __init__(self) -> None:
        self.applied: list[tuple[float, float]] = []

    def set_speeds(self, left: float, right: float) -> None:
        self.applied.append((left, right))

    def stop(self) -> None:
        pass

    def close(self) -> None:
        pass


def post(base: str, path: str, body: dict[str, object] | None = None, token: str = "secret"):
    request = Request(
        f"{base}{path}",
        data=json.dumps(body or {}).encode(),
        headers={"Content-Type": "application/json", "X-Edge-Token": token},
        method="POST",
    )
    try:
        with urlopen(request, timeout=2) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


def test_http_receiver_exposes_authenticated_bounded_command_flow() -> None:
    now = datetime.now(timezone.utc)
    motor = RecordingMotor()
    service = EdgeCommandService(LocalSafetySupervisor(motor), token="secret")
    server = create_server(service, host="127.0.0.1", port=0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert post(base, "/arm")[0] == 200
        assert post(base, "/heartbeat")[0] == 200
        status, ack = post(
            base,
            "/command",
            {
                "commandId": "cmd-1",
                "missionId": "mission-1",
                "sequence": 1,
                "action": "FOLLOW_PIPE",
                "leftSpeed": 0.12,
                "rightSpeed": 0.10,
                "issuedAt": now.isoformat(),
                "expiresAt": (now + timedelta(seconds=2)).isoformat(),
            },
        )
        assert status == 200
        assert ack["accepted"] is True
        assert motor.applied == [(0.12, 0.10)]

        assert post(base, "/command", {"action": "FOLLOW_PIPE"})[0] == 400
        assert post(base, "/arm", token="wrong")[0] == 401
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_http_receiver_defaults_to_loopback() -> None:
    service = EdgeCommandService(LocalSafetySupervisor(RecordingMotor()), token="secret")
    server = create_server(service, port=0)
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()


def test_http_receiver_allows_laptop_on_explicit_controller_cidr() -> None:
    service = EdgeCommandService(LocalSafetySupervisor(RecordingMotor()), token="secret")
    server = create_server(
        service,
        host="127.0.0.1",
        port=0,
        allowed_clients=("127.0.0.1/32",),
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert post(base, "/arm")[0] == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_http_receiver_rejects_clients_outside_explicit_allowlist() -> None:
    service = EdgeCommandService(LocalSafetySupervisor(RecordingMotor()), token="secret")
    server = create_server(
        service,
        host="127.0.0.1",
        port=0,
        allowed_clients=("192.168.100.50/32",),
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert post(base, "/arm")[0] == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize(
    "host",
    ("", "0", "0.0.0.0", "::", "0:0:0:0:0:0:0:0"),
)
def test_http_receiver_rejects_wildcard_bind(host: str) -> None:
    service = EdgeCommandService(LocalSafetySupervisor(RecordingMotor()), token="secret")

    with pytest.raises(ValueError, match="specific trusted interface"):
        create_server(service, host=host, port=0)


def test_http_receiver_requires_nonempty_controller_allowlist() -> None:
    service = EdgeCommandService(LocalSafetySupervisor(RecordingMotor()), token="secret")

    with pytest.raises(ValueError, match="at least one allowed client"):
        create_server(service, host="127.0.0.1", port=0, allowed_clients=())


def test_server_lan_bind_requires_explicit_controller_allowlist(monkeypatch) -> None:
    monkeypatch.setenv("PIPECHECKKK_MOTOR_HOST", "192.168.100.246")
    monkeypatch.delenv("PIPECHECKKK_MOTOR_ALLOWED_CLIENTS", raising=False)

    with pytest.raises(SystemExit, match="ALLOWED_CLIENTS"):
        motor_network_config()


def test_server_preserves_explicit_pi_lan_bind_and_laptop_cidr(monkeypatch) -> None:
    monkeypatch.setenv("PIPECHECKKK_MOTOR_HOST", "192.168.100.246")
    monkeypatch.setenv("PIPECHECKKK_MOTOR_ALLOWED_CLIENTS", "192.168.100.50/32")

    assert motor_network_config() == (
        "192.168.100.246",
        ("192.168.100.50/32",),
    )
