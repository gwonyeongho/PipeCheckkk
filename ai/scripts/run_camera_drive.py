#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def request_json(url: str, *, method: str = "GET", payload: dict | None = None) -> dict:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=body,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=10) as response:  # noqa: S310 - local operator API
            return json.load(response)
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {error.code}: {detail}") from error


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Raspberry Pi snapshot -> perception -> PID -> WebSocket simulation loop"
    )
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--snapshot",
        default="http://192.168.100.246:8081/snapshot.jpg",
    )
    parser.add_argument("--hz", type=float, default=2.0)
    parser.add_argument("--iterations", type=int, default=0, help="0 means run until Ctrl+C")
    args = parser.parse_args()

    mission = request_json(f"{args.api}/api/mission")
    if mission.get("state") != "RUNNING":
        raise SystemExit("Mission is not RUNNING. Start it from the dashboard first.")

    interval = 1.0 / max(0.1, args.hz)
    completed = 0
    try:
        while args.iterations == 0 or completed < args.iterations:
            started = time.monotonic()
            result = request_json(
                f"{args.api}/api/drive/camera-step",
                method="POST",
                payload={"snapshotUrl": args.snapshot},
            )
            command = result["command"]
            perception = result["perception"]
            print(
                json.dumps(
                    {
                        "model": perception["modelName"],
                        "confidence": perception["confidence"],
                        "centerError": perception["centerError"],
                        "action": command["action"],
                        "left": command["leftSpeed"],
                        "right": command["rightSpeed"],
                        "controlMode": command["controlMode"],
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            completed += 1
            time.sleep(max(0.0, interval - (time.monotonic() - started)))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
