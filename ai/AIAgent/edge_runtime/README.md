# PipeCheckkk Edge Runtime Overlay

This directory mirrors the Raspberry Pi runtime package from `/home/ssafy/sewer-robot-edge/edge` so AI-controlled motor protocol changes are versioned and tested under `ai/AIAgent/`.

## V3 reverse support

The V3 contact recovery path uses a positive wheel magnitude with a dedicated `BACKWARD` action:

1. Laptop V3 emits `AI_NAVIGATION_V3_BACKWARD` with throttle `0.20`.
2. `DriveController` translates it to Edge action `BACKWARD` with positive wheel magnitudes.
3. Pi `LocalSafetySupervisor` validates the command, then passes negative internal speeds to `SafeMotorDriver`.
4. `SafeMotorDriver` reverses both H-bridge IN pin pairs and applies bounded PWM duty.

The network protocol continues to reject negative wheel speeds. This prevents arbitrary signed values from bypassing action validation.

## Motor server network boundary

The motor HTTP server defaults to `127.0.0.1:8765` and accepts loopback clients only. It rejects wildcard binds (`0.0.0.0` and `::`). The `X-Edge-Token` is sent over plain HTTP, so do not expose this service to an untrusted or routed network.

For a direct, trusted LAN, bind the Pi's **specific LAN address** and allow only the AI controller address (single IP or narrowly scoped CIDR):

```bash
export PIPECHECKKK_MOTOR_HOST=192.168.100.246
export PIPECHECKKK_MOTOR_ALLOWED_CLIENTS=192.168.100.50/32
export PIPECHECKKK_EDGE_TOKEN='same-random-token-as-ai-controller'
export PIPECHECKKK_REAL_MOTOR=enabled
python -m edge.motor.server
```

`PIPECHECKKK_MOTOR_ALLOWED_CLIENTS` is mandatory whenever the bind is not loopback. Keep firewall rules limited to the same controller IP as a second boundary. Never use `0.0.0.0`, `::`, or a broad public CIDR. Use a private direct LAN/VPN or add TLS before crossing any untrusted network.

## Test

```bash
cd ai/AIAgent
PYTHONPATH=edge_runtime ../.venv/bin/python -m pytest -q edge_runtime/edge/motor/tests edge_runtime/edge/sensors/tests
```

## Deploy changed motor files

The runtime files changed by this integration are:

```text
edge/motor/driver.py
edge/motor/local_safety.py
edge/motor/command_receiver.py
edge/motor/server.py
```

After copying them to `/home/ssafy/sewer-robot-edge/edge/motor/`, restart `pipecheckkk-motor.service`. Deployment verification must keep the service disarmed and must not issue a motor command.
