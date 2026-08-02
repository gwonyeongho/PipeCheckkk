import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from pipecheckkk_ai.api import EventHub, create_app, create_runtime_app, stream_events
from pipecheckkk_ai.command.bridge import CommandBridge
from pipecheckkk_ai.local_planner import LocalFreeSpacePlanner
from pipecheckkk_ai.models import (
    PerceptionResult,
    ProgressAnnouncement,
    utc_now,
)
from pipecheckkk_ai_v2.policy import NavigationPolicyV2, PolicyPrediction
from pipecheckkk_ai_v2.router import NavigationRouter
from pipecheckkk_ai_v3.adapter import CameraUltrasonicPlannerV3


def test_cors_allows_c102_frontend_dev_origin() -> None:
    client = TestClient(create_app())

    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def navigation_router_with_v2() -> NavigationRouter:
    return NavigationRouter(
        v1=LocalFreeSpacePlanner(),
        v2=NavigationPolicyV2(
            predictor=lambda _features: PolicyPrediction(
                steering=0.75,
                throttle=0.4,
                confidence=0.9,
                left_score=0.1,
                right_score=0.9,
                clear_score=0.0,
            )
        ),
    )


class FakeProgressProvider:
    def generate_progress_announcement(self, **kwargs) -> ProgressAnnouncement:
        messages = {
            "OBSTACLE_DETECTED": "전방 장애물을 인식해 우측 회피를 시작합니다.",
            "OBSTACLE_AVOIDANCE_COMPLETED": "장애물 회피 완료 후 탐사를 계속합니다.",
            "EXPLORATION_UNAVAILABLE": "경로가 차단되어 현재 구간은 탐사 불가 상태입니다.",
            "DEFECT_DETECTED": "관로에서 결함을 발견했습니다.",
        }
        event_type = kwargs["event_type"]
        return ProgressAnnouncement(
            mission_id=kwargs["mission_id"],
            mission_state=kwargs["mission_state"],
            event_type=event_type,
            message=messages[event_type.value],
            generated_at=utc_now(),
            latency_ms=5,
            status="ready",
        )


def test_progress_summary_api_and_websocket_start_with_idle_snapshot() -> None:
    with TestClient(create_app(progress_provider=FakeProgressProvider())) as client:
        response = client.get("/api/progress-summary")
        with client.websocket_connect("/ws/events") as websocket:
            mission_message = websocket.receive_json()
            progress_message = websocket.receive_json()

    assert response.status_code == 200
    assert response.json()["status"] == "idle"
    assert mission_message["type"] == "mission.snapshot"
    assert progress_message["type"] == "progress.summary"
    assert progress_message["summary"]["status"] == "idle"


def test_websocket_subscribes_before_sending_initial_snapshots() -> None:
    app = create_app(progress_provider=FakeProgressProvider())
    hub = EventHub()

    class FakeWebSocket:
        def __init__(self) -> None:
            self.subscriber_counts: list[int] = []

        async def accept(self) -> None:
            return None

        async def send_json(self, _payload) -> None:
            self.subscriber_counts.append(hub.subscriber_count)

        async def receive(self):
            return {"type": "websocket.disconnect"}

    socket = FakeWebSocket()
    asyncio.run(
        stream_events(
            socket,
            app.state.agent,
            hub,
            app.state.progress_service,
        )
    )

    assert socket.subscriber_counts
    assert socket.subscriber_counts[0] == 1


def test_confirmed_defect_generates_qwen_progress_summary() -> None:
    with TestClient(create_app(progress_provider=FakeProgressProvider())) as client:
        started = client.post("/api/mission/start", json={"area": "결함 알림 시험"})
        mission_id = started.json()["missionId"]
        response = client.post(
            "/api/progress-summary/defect",
            json={
                "eventId": "defect-1",
                "missionId": mission_id,
                "defectType": "CRACK",
                "confidence": 0.91,
                "locationM": 2.4,
            },
        )
        deadline = time.monotonic() + 2.0
        summary = client.get("/api/progress-summary").json()
        while summary["status"] == "pending" and time.monotonic() < deadline:
            time.sleep(0.01)
            summary = client.get("/api/progress-summary").json()

    assert started.status_code == 200
    assert response.status_code == 202
    assert summary["eventType"] == "DEFECT_DETECTED"
    assert summary["status"] == "ready"


def test_defect_progress_endpoint_rejects_remote_lan_clients() -> None:
    app = create_app(progress_provider=FakeProgressProvider())
    # TestClient exposes the configured address as request.client.host.
    with TestClient(app, client=("192.168.100.77", 50000)) as client:
        started = client.post("/api/mission/start", json={"area": "원격 차단 시험"})
        response = client.post(
            "/api/progress-summary/defect",
            json={
                "eventId": "defect-remote",
                "missionId": started.json()["missionId"],
                "defectType": "CRACK",
                "confidence": 0.91,
                "locationM": 2.4,
            },
        )

    assert response.status_code == 403


def test_defect_progress_endpoint_is_idempotent_and_rate_limited() -> None:
    with TestClient(create_app(progress_provider=FakeProgressProvider())) as client:
        started = client.post("/api/mission/start", json={"area": "중복 방지 시험"})
        mission_id = started.json()["missionId"]
        payload = {
            "eventId": "defect-idempotent",
            "missionId": mission_id,
            "defectType": "CRACK",
            "confidence": 0.91,
            "locationM": 2.4,
        }
        first = client.post("/api/progress-summary/defect", json=payload)
        duplicate = client.post("/api/progress-summary/defect", json=payload)
        second = client.post(
            "/api/progress-summary/defect",
            json={**payload, "eventId": "defect-too-fast"},
        )

    assert first.status_code == 202
    assert duplicate.status_code == 200
    assert duplicate.json() == {"accepted": False}
    assert second.status_code == 429


def test_blocked_mission_generates_exploration_unavailable_summary() -> None:
    with TestClient(create_app(progress_provider=FakeProgressProvider())) as client:
        assert client.post(
            "/api/mission/start", json={"area": "Qwen 진행 요약 시험"}
        ).status_code == 200
        blocked = client.post(
            "/api/mission/blocked",
            json={"reason": "좌우 경로 차단", "retryCount": 3},
        )
        deadline = time.monotonic() + 2.0
        summary = client.get("/api/progress-summary").json()
        while summary["status"] == "pending" and time.monotonic() < deadline:
            time.sleep(0.01)
            summary = client.get("/api/progress-summary").json()

    assert blocked.status_code == 200
    assert summary["status"] == "ready"
    assert summary["eventType"] == "EXPLORATION_UNAVAILABLE"
    assert "탐사 불가" in summary["message"]


def test_navigation_api_switches_between_v1_and_v2() -> None:
    client = TestClient(create_app(navigation_router=navigation_router_with_v2()))

    initial = client.get("/api/navigation").json()
    switched = client.put("/api/navigation", json={"version": "v2"})
    drive = client.get("/api/drive").json()

    assert initial == {
        "activeVersion": "v1",
        "v1Available": True,
        "v2Available": True,
        "v3Available": False,
        "v4Available": False,
        "v1Label": "V1 LocalFreeSpacePlanner",
        "v2Label": "V2 Neural Navigation Policy",
        "v3Label": "V3 Camera + Ultrasonic Reference Policy",
        "v4Label": "V4 Reference Detour + Path Rejoin Policy",
    }
    assert switched.status_code == 200
    assert switched.json()["activeVersion"] == "v2"
    assert drive["decisionModel"] == "pipecheckkk-ai-v2-neural-policy"


def test_navigation_api_exposes_and_selects_reference_v3() -> None:
    router = NavigationRouter(
        v1=LocalFreeSpacePlanner(),
        v2=None,
        v3=CameraUltrasonicPlannerV3(),
    )
    client = TestClient(create_app(navigation_router=router))

    initial = client.get("/api/navigation").json()
    switched = client.put("/api/navigation", json={"version": "v3"})
    drive = client.get("/api/drive").json()

    assert initial["v3Available"] is True
    assert initial["v3Label"] == "V3 Camera + Ultrasonic Reference Policy"
    assert switched.status_code == 200
    assert switched.json()["activeVersion"] == "v3"
    assert drive["decisionModel"] == "camera-ultrasonic-reference-v3"


def test_navigation_api_rejects_switch_while_mission_is_running() -> None:
    client = TestClient(create_app(navigation_router=navigation_router_with_v2()))
    assert client.post("/api/mission/start", json={"area": "V2 전환 시험"}).status_code == 200

    response = client.put("/api/navigation", json={"version": "v2"})

    assert response.status_code == 409


def test_navigation_api_reports_unavailable_v2_model() -> None:
    router = NavigationRouter(v1=LocalFreeSpacePlanner(), v2=None)
    client = TestClient(create_app(navigation_router=router))

    response = client.put("/api/navigation", json={"version": "v2"})

    assert response.status_code == 409
    assert client.get("/api/navigation").json()["v2Available"] is False


class ApiFakeEdgeClient:
    def __init__(self) -> None:
        self.armed = False
        self.commands: list[dict[str, object]] = []
        self.stop_sequences: list[int] = []
        self.front_distance_m: float | None = 0.5
        self.heartbeat_count = 0

    def health(self):
        return {
            "ok": True,
            "armed": self.armed,
            "emergencyStop": False,
            "frontDistanceM": self.front_distance_m,
        }

    def arm(self) -> dict[str, object]:
        self.armed = True
        return {"armed": True, "reason": "ARMED"}

    def heartbeat(self) -> dict[str, object]:
        self.heartbeat_count += 1
        return {"ok": True, "armed": self.armed}

    def command(self, payload: dict[str, object]) -> dict[str, object]:
        self.commands.append(payload)
        return {
            "commandId": payload["commandId"],
            "sequence": payload["sequence"],
            "accepted": True,
            "reason": "COMMAND_APPLIED",
            "appliedLeftSpeed": payload["leftSpeed"],
            "appliedRightSpeed": payload["rightSpeed"],
            "timestamp": payload["issuedAt"],
        }

    def stop(self, sequence: int) -> dict[str, object]:
        self.stop_sequences.append(sequence)
        return {"accepted": True, "reason": "STOP_APPLIED", "sequence": sequence}

    def disarm(self) -> dict[str, object]:
        self.armed = False
        return {"armed": False, "reason": "DISARMED"}


class FakePerceptionProvider:
    name = "fake-pipe-model"

    def analyze(self, image_bytes: bytes) -> PerceptionResult:
        assert image_bytes == b"jpeg-frame"
        return PerceptionResult(
            model_name=self.name,
            backend="test",
            center_error=0.3,
            confidence=0.91,
            latency_ms=4.2,
            image_width=640,
            image_height=480,
            safe_for_control=True,
            path_blocked_probability=0.05,
            left_free_score=0.82,
            center_free_score=0.96,
            right_free_score=0.78,
            free_space_profile=[0.55, 0.68, 0.80, 0.91, 0.98, 0.90, 0.78, 0.65, 0.52],
            note="synthetic provider",
        )


class ObstaclePerceptionProvider(FakePerceptionProvider):
    name = "depth-freespace"

    def analyze(self, image_bytes: bytes) -> PerceptionResult:
        result = super().analyze(image_bytes)
        return result.model_copy(
            update={
                "model_name": self.name,
                "path_blocked_probability": 0.92,
                "left_free_score": 0.81,
                "center_free_score": 0.08,
                "right_free_score": 0.22,
                "free_space_profile": [0.95, 0.90, 0.82, 0.30, 0.08, 0.10, 0.14, 0.20, 0.25],
            }
        )


class LoadTrackingPerceptionProvider(FakePerceptionProvider):
    def __init__(self) -> None:
        self.loaded = False

    def load(self) -> None:
        self.loaded = True


class LoadAwareEdgeClient(ApiFakeEdgeClient):
    def __init__(self, perception: LoadTrackingPerceptionProvider) -> None:
        super().__init__()
        self.perception = perception

    def arm(self) -> dict[str, object]:
        assert self.perception.loaded is True
        return super().arm()


class SlowPerceptionProvider(FakePerceptionProvider):
    def analyze(self, image_bytes: bytes) -> PerceptionResult:
        time.sleep(0.65)
        return super().analyze(image_bytes)


class AvoidThenClearPerceptionProvider(FakePerceptionProvider):
    def __init__(self) -> None:
        self.calls = 0

    def analyze(self, image_bytes: bytes) -> PerceptionResult:
        self.calls += 1
        result = super().analyze(image_bytes)
        if self.calls <= 2:
            return result.model_copy(
                update={
                    "path_blocked_probability": 0.9,
                    "left_free_score": 0.8,
                    "center_free_score": 0.1,
                    "right_free_score": 0.2,
                    "free_space_profile": [0.94, 0.90, 0.82, 0.30, 0.10, 0.12, 0.18, 0.20, 0.22],
                }
            )
        return result.model_copy(
            update={
                "path_blocked_probability": 0.1,
                "left_free_score": 0.8,
                "center_free_score": 0.9,
                "right_free_score": 0.8,
                "free_space_profile": [0.62, 0.72, 0.82, 0.92, 0.98, 0.92, 0.82, 0.72, 0.62],
            }
        )


def test_camera_step_generates_obstacle_detected_then_avoidance_completed_summary() -> None:
    with TestClient(
        create_app(
            perception_provider=AvoidThenClearPerceptionProvider(),
            snapshot_fetcher=lambda _url: b"jpeg-frame",
            progress_provider=FakeProgressProvider(),
        )
    ) as client:
        client.post("/api/mission/start", json={"area": "장애물 안내 시험"})

        client.post(
            "/api/drive/camera-step",
            json={"snapshotUrl": "http://camera/snapshot.jpg", "ultrasonicDistanceM": 1.0},
        )
        deadline = time.monotonic() + 2.0
        detected = client.get("/api/progress-summary").json()
        while detected["status"] == "pending" and time.monotonic() < deadline:
            time.sleep(0.01)
            detected = client.get("/api/progress-summary").json()

        for _ in range(4):
            client.post(
                "/api/drive/camera-step",
                json={
                    "snapshotUrl": "http://camera/snapshot.jpg",
                    "ultrasonicDistanceM": 1.0,
                },
            )
        deadline = time.monotonic() + 2.0
        completed = client.get("/api/progress-summary").json()
        while completed["status"] == "pending" and time.monotonic() < deadline:
            time.sleep(0.01)
            completed = client.get("/api/progress-summary").json()

    assert detected["eventType"] == "OBSTACLE_DETECTED"
    assert "장애물" in detected["message"]
    assert completed["eventType"] == "OBSTACLE_AVOIDANCE_COMPLETED"
    assert "회피 완료" in completed["message"]


def test_camera_step_connects_depth_perception_local_planner_and_command() -> None:
    client = TestClient(
        create_app(
            perception_provider=FakePerceptionProvider(),
            snapshot_fetcher=lambda _url: b"jpeg-frame",
        )
    )
    client.post("/api/mission/start", json={"area": "카메라 시험 관로"})

    response = client.post(
        "/api/drive/camera-step",
        json={"snapshotUrl": "http://camera/snapshot.jpg", "ultrasonicDistanceM": 1.0},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["perception"]["modelName"] == "fake-pipe-model"
    assert payload["command"]["action"] == "AI_LOCAL_PLAN"
    assert 0 < payload["command"]["leftSpeed"] <= 0.90
    assert 0 < payload["command"]["rightSpeed"] <= 0.90
    assert payload["command"]["controlMode"] == "simulation-no-motor"


def test_default_app_uses_general_depth_freespace_perception() -> None:
    app = create_app()

    assert app.state.perception_provider.name == "depth-freespace"


def test_drive_status_reports_continuous_real_motor_mode_when_bridge_is_configured() -> None:
    edge = ApiFakeEdgeClient()
    client = TestClient(
        create_app(
            command_bridge=CommandBridge(edge),
            auto_drive_loop=True,
        )
    )

    response = client.get("/api/drive")

    assert response.status_code == 200
    assert response.json()["loopMode"] == "continuous"
    assert response.json()["controlMode"] == "real-motor"


def test_autonomy_loop_dispatches_commands_after_start_and_stops_after_completion() -> None:
    edge = ApiFakeEdgeClient()
    edge.front_distance_m = None
    app = create_app(
        command_bridge=CommandBridge(edge),
        perception_provider=FakePerceptionProvider(),
        snapshot_fetcher=lambda _url: b"jpeg-frame",
        auto_drive_loop=True,
        drive_loop_interval_s=0.01,
    )

    with TestClient(app) as client:
        started = client.post("/api/mission/start", json={"area": "자동 주행 시험"})
        assert started.status_code == 200

        deadline = time.monotonic() + 1.0
        while not edge.commands and time.monotonic() < deadline:
            time.sleep(0.01)
        assert edge.commands
        left_speed = float(edge.commands[0]["leftSpeed"])
        right_speed = float(edge.commands[0]["rightSpeed"])
        assert left_speed <= 0.90
        assert right_speed <= 0.90
        assert edge.commands[0]["action"] == "AI_LOCAL_PLAN"
        assert left_speed > 0
        assert right_speed > 0

        completed = client.post("/api/mission/complete")
        assert completed.status_code == 200
        dispatched = len(edge.commands)
        time.sleep(0.05)
        assert len(edge.commands) == dispatched
        assert edge.armed is False


def test_autonomy_loop_steers_toward_ai_depth_profile_open_side() -> None:
    edge = ApiFakeEdgeClient()
    app = create_app(
        command_bridge=CommandBridge(edge),
        perception_provider=ObstaclePerceptionProvider(),
        snapshot_fetcher=lambda _url: b"jpeg-frame",
        auto_drive_loop=True,
        drive_loop_interval_s=0.01,
    )

    with TestClient(app) as client:
        started = client.post("/api/mission/start", json={"area": "장애물 회피 시험"})
        assert started.status_code == 200

        deadline = time.monotonic() + 1.0
        while not edge.commands and time.monotonic() < deadline:
            time.sleep(0.01)

        assert edge.commands
        assert edge.commands[0]["action"] == "AI_LOCAL_PLAN"
        assert float(edge.commands[0]["leftSpeed"]) < float(edge.commands[0]["rightSpeed"])
        assert float(edge.commands[0]["leftSpeed"]) <= 0.90
        assert float(edge.commands[0]["rightSpeed"]) <= 0.90


def test_v2_camera_step_uses_neural_right_avoidance_and_never_crosses() -> None:
    client = TestClient(
        create_app(
            perception_provider=ObstaclePerceptionProvider(),
            snapshot_fetcher=lambda _url: b"jpeg-frame",
            navigation_router=navigation_router_with_v2(),
        )
    )
    assert client.put("/api/navigation", json={"version": "v2"}).status_code == 200
    assert client.post("/api/mission/start", json={"area": "V2 장애물 시험"}).status_code == 200

    response = client.post(
        "/api/drive/camera-step",
        json={"snapshotUrl": "http://camera.test/snapshot.jpg"},
    )
    drive = client.get("/api/drive").json()

    assert response.status_code == 200
    assert drive["decisionModel"] == "pipecheckkk-ai-v2-neural-policy"
    assert drive["latestPlan"]["action"] == "AI_NAVIGATION_V2_AVOID_RIGHT"
    assert drive["latestCommand"]["decisionModel"] == "pipecheckkk-ai-v2-neural-policy"
    assert "CROSS" not in drive["latestPlan"]["action"]
    assert drive["latestCommand"]["leftSpeed"] > drive["latestCommand"]["rightSpeed"]


def test_mission_loads_perception_before_edge_arm() -> None:
    perception = LoadTrackingPerceptionProvider()
    edge = LoadAwareEdgeClient(perception)
    client = TestClient(
        create_app(
            command_bridge=CommandBridge(edge),
            perception_provider=perception,
        )
    )

    response = client.post("/api/mission/start", json={"area": "모델 준비 순서 시험"})

    assert response.status_code == 200
    assert perception.loaded is True
    assert edge.armed is True


def test_autonomy_loop_clears_robot_body_and_counter_steers_to_original_direction() -> None:
    class RecordingRouter(NavigationRouter):
        def __init__(self, **kwargs) -> None:
            super().__init__(**kwargs)
            self.plans = []

        def plan(self, perception, *, ultrasonic_distance_m):
            result = super().plan(
                perception,
                ultrasonic_distance_m=ultrasonic_distance_m,
            )
            self.plans.append(result)
            return result

    edge = ApiFakeEdgeClient()
    planner = LocalFreeSpacePlanner()
    navigation = RecordingRouter(
        v1=planner,
        v2=None,
        robot_length_m=0.001,
        body_clearance_margin_m=0.0,
        minimum_avoidance_s=0.01,
    )
    app = create_app(
        command_bridge=CommandBridge(edge),
        perception_provider=AvoidThenClearPerceptionProvider(),
        snapshot_fetcher=lambda _url: b"jpeg-frame",
        auto_drive_loop=True,
        drive_loop_interval_s=0.01,
        navigation_router=navigation,
    )

    with TestClient(app) as client:
        response = client.post("/api/mission/start", json={"area": "원래 방향 복귀 시험"})
        assert response.status_code == 200

        deadline = time.monotonic() + 1.0
        actions: set[str] = set()
        while time.monotonic() < deadline:
            actions = {plan.action for plan in navigation.plans}
            if "AI_PATH_RECOVER_RIGHT" in actions and len(edge.commands) >= len(navigation.plans):
                break
            time.sleep(0.01)

        assert len(edge.commands) >= 3
        assert "AI_LOCAL_PLAN" in actions
        assert "AI_PATH_BODY_CLEARANCE" in actions
        assert "AI_PATH_RECOVER_RIGHT" in actions

        avoid_index = next(
            index for index, plan in enumerate(navigation.plans) if "강제 회피" in plan.reason
        )
        clearance_index = next(
            index
            for index, plan in enumerate(navigation.plans)
            if plan.action == "AI_PATH_BODY_CLEARANCE"
        )
        recovery_index = next(
            index
            for index, plan in enumerate(navigation.plans)
            if plan.action == "AI_PATH_RECOVER_RIGHT"
        )
        avoid = edge.commands[avoid_index]
        clearance = edge.commands[clearance_index]
        recovery = edge.commands[recovery_index]
        assert float(avoid["leftSpeed"]) < float(avoid["rightSpeed"])
        assert float(clearance["leftSpeed"]) == pytest.approx(float(clearance["rightSpeed"]))
        assert float(recovery["leftSpeed"]) > float(recovery["rightSpeed"])


def test_heartbeat_continues_while_slow_perception_is_running() -> None:
    edge = ApiFakeEdgeClient()
    app = create_app(
        command_bridge=CommandBridge(edge),
        perception_provider=SlowPerceptionProvider(),
        snapshot_fetcher=lambda _url: b"jpeg-frame",
        auto_drive_loop=True,
        drive_loop_interval_s=0.01,
    )

    with TestClient(app) as client:
        response = client.post("/api/mission/start", json={"area": "느린 추론 시험"})
        assert response.status_code == 200
        time.sleep(0.5)

        assert edge.heartbeat_count >= 2


def test_runtime_app_falls_back_to_v1_when_v2_weight_is_corrupt(
    monkeypatch,
    tmp_path,
) -> None:
    corrupt_weight = tmp_path / "corrupt-navigation-v2.pt"
    corrupt_weight.write_bytes(b"not-a-pytorch-checkpoint")
    monkeypatch.delenv("PIPECHECKKK_EDGE_URL", raising=False)
    monkeypatch.delenv("PIPECHECKKK_EDGE_TOKEN", raising=False)
    monkeypatch.setenv("PIPECHECKKK_NAVIGATION_V2_MODEL", str(corrupt_weight))
    monkeypatch.setenv("PIPECHECKKK_NAVIGATION_VERSION", "v2")

    with pytest.warns(RuntimeWarning, match="V2 navigation model"):
        runtime_app = create_runtime_app()

    response = TestClient(runtime_app).get("/api/navigation")
    assert response.status_code == 200
    assert response.json()["activeVersion"] == "v1"
    assert response.json()["v2Available"] is False
    assert response.json()["v3Available"] is True


def test_runtime_app_can_start_with_reference_v3(monkeypatch) -> None:
    monkeypatch.delenv("PIPECHECKKK_EDGE_URL", raising=False)
    monkeypatch.delenv("PIPECHECKKK_EDGE_TOKEN", raising=False)
    monkeypatch.setenv("PIPECHECKKK_NAVIGATION_VERSION", "v3")

    runtime_app = create_runtime_app()
    response = TestClient(runtime_app).get("/api/navigation")

    assert response.status_code == 200
    assert response.json()["activeVersion"] == "v3"
    assert response.json()["v3Available"] is True
    assert TestClient(runtime_app).get("/api/drive").json()["decisionModel"] == (
        "camera-ultrasonic-reference-v3"
    )


def test_runtime_app_enables_real_bridge_only_when_edge_environment_is_configured(monkeypatch) -> None:
    monkeypatch.setenv("PIPECHECKKK_EDGE_URL", "http://192.168.100.246:8765")
    monkeypatch.setenv("PIPECHECKKK_EDGE_TOKEN", "secret")

    runtime_app = create_runtime_app()

    assert runtime_app.state.command_bridge is not None
    assert TestClient(runtime_app).get("/health").json()["controlMode"] == "real-motor"


def test_real_motor_bridge_arms_on_start_dispatches_bounded_command_and_stops_on_complete() -> None:
    edge = ApiFakeEdgeClient()
    bridge = CommandBridge(edge)
    client = TestClient(
        create_app(
            command_bridge=bridge,
            perception_provider=FakePerceptionProvider(),
        )
    )

    started = client.post("/api/mission/start", json={"area": "실제 모터 시험 관로"})
    assert started.status_code == 200
    assert started.json()["controlMode"] == "real-motor"
    assert edge.armed is True

    response = client.post(
        "/api/drive/step",
        json={
            "centerError": 0.0,
            "perceptionConfidence": 0.95,
            "frameAgeS": 0.1,
            "ultrasonicDistanceM": 1.0,
            "perceptionModel": "opencv-pipe",
        },
    )
    assert response.status_code == 200
    assert response.json()["controlMode"] == "real-motor"
    assert edge.commands[-1]["leftSpeed"] == 0.90
    assert edge.commands[-1]["rightSpeed"] == 0.90

    edge_status = client.get("/api/edge").json()
    assert edge_status["armed"] is True
    assert edge_status["latestSequence"] == 1

    assert client.post("/api/mission/complete").status_code == 200
    assert edge.armed is False
    assert edge.stop_sequences


def test_real_motor_start_fails_closed_when_edge_preflight_fails() -> None:
    edge = ApiFakeEdgeClient()
    edge.health = lambda: {"ok": False, "armed": False, "emergencyStop": False}
    client = TestClient(
        create_app(
            command_bridge=CommandBridge(edge),
            perception_provider=FakePerceptionProvider(),
        )
    )

    response = client.post("/api/mission/start", json={"area": "오프라인 시험"})

    assert response.status_code == 503
    mission = client.get("/api/mission").json()
    assert mission["state"] == "ERROR"
    assert mission["agentAction"] == "STOP"
    assert edge.armed is False


def test_model_preloads_without_edge_and_reports_loaded() -> None:
    perception = LoadTrackingPerceptionProvider()
    app = create_app(
        perception_provider=perception,
        command_bridge=None,
        preload_perception=True,
    )

    with TestClient(app) as client:
        response = client.get("/api/models")

    assert response.status_code == 200
    assert perception.loaded is True
    assert response.json()["perception"]["loaded"] is True


def test_model_status_reports_downloaded_swappable_backends(monkeypatch) -> None:
    monkeypatch.setattr(
        "pipecheckkk_ai.api.model_files_present",
        lambda _name: True,
    )
    client = TestClient(create_app())

    response = client.get("/api/models")

    assert response.status_code == 200
    payload = response.json()
    assert payload["perception"]["name"] == "depth-anything-v2-small"
    assert payload["perception"]["downloaded"] is True
    assert payload["decision"]["name"] == "qwen2.5-vl-3b-instruct-awq"
    assert payload["decision"]["downloaded"] is True
    assert payload["decision"]["loaded"] is False


def test_start_and_blocked_flow_is_exposed_as_truthful_api_state() -> None:
    client = TestClient(create_app())

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {
        "ok": True,
        "service": "pipecheckkk-ai",
        "controlMode": "simulation-no-motor",
    }

    started = client.post("/api/mission/start", json={"area": "원통형 시험 관로"})
    assert started.status_code == 200
    assert started.json()["state"] == "RUNNING"
    assert started.json()["distanceM"] is None
    assert started.json()["batteryPercent"] is None
    assert started.json()["controlMode"] == "simulation-no-motor"

    failed = client.post(
        "/api/mission/blocked",
        json={
            "reason": "좌우 회피 공간이 모두 안전 기준보다 작습니다.",
            "retryCount": 3,
        },
    )
    assert failed.status_code == 200
    assert failed.json()["state"] == "FAILED_BLOCKED"
    assert failed.json()["agentAction"] == "STOP"
    assert failed.json()["reportAvailable"] is False

    logs = client.get("/api/logs").json()
    assert [item["category"] for item in logs[-4:]] == [
        "SCENE",
        "DECISION",
        "SAFETY",
        "MISSION",
    ]


def test_telemetry_endpoint_lets_agent_choose_avoidance_then_abort_blocked_path() -> None:
    client = TestClient(create_app())
    client.post("/api/mission/start", json={"area": "원통형 시험 관로"})

    avoid = client.post(
        "/api/mission/telemetry",
        json={
            "cameraConnected": True,
            "frameAgeS": 0.1,
            "ultrasonicDistanceM": 0.16,
            "pathBlockedProbability": 0.91,
            "leftFreeScore": 0.72,
            "rightFreeScore": 0.18,
            "recoveryAttempts": 0,
        },
    )
    assert avoid.status_code == 200
    assert avoid.json()["action"] == "AVOID_LEFT"
    assert avoid.json()["missionState"] == "RUNNING"

    blocked = client.post(
        "/api/mission/telemetry",
        json={
            "cameraConnected": True,
            "frameAgeS": 0.1,
            "ultrasonicDistanceM": 0.14,
            "pathBlockedProbability": 0.96,
            "leftFreeScore": 0.12,
            "rightFreeScore": 0.19,
            "recoveryAttempts": 3,
        },
    )
    assert blocked.status_code == 200
    assert blocked.json()["action"] == "ABORT_MISSION"
    assert blocked.json()["missionState"] == "FAILED_BLOCKED"
    assert client.get("/api/mission").json()["state"] == "FAILED_BLOCKED"


def test_drive_step_exposes_pid_command_without_executing_motors() -> None:
    client = TestClient(create_app())
    assert client.post("/api/mission/start", json={"area": "주행 시험 관로"}).status_code == 200

    response = client.post(
        "/api/drive/step",
        json={
            "centerError": 0.4,
            "perceptionConfidence": 0.93,
            "frameAgeS": 0.1,
            "ultrasonicDistanceM": 1.0,
            "perceptionModel": "segformer-b2",
        },
    )

    assert response.status_code == 200
    command = response.json()
    assert command["action"] == "FOLLOW_PIPE"
    assert command["leftSpeed"] > command["rightSpeed"]
    assert command["ttlMs"] == 1000
    assert command["controlMode"] == "simulation-no-motor"
    assert command["perceptionModel"] == "segformer-b2"

    drive = client.get("/api/drive")
    assert drive.status_code == 200
    assert drive.json()["latestCommand"]["commandId"] == command["commandId"]


def test_websocket_sends_canonical_snapshot_before_live_events() -> None:
    client = TestClient(create_app())

    with client.websocket_connect("/ws/events") as websocket:
        payload = websocket.receive_json()

    assert payload["type"] == "mission.snapshot"
    assert payload["mission"]["state"] == "IDLE"
    assert payload["mission"]["distanceM"] is None


def test_websocket_pushes_agent_events_and_terminal_state_without_reload() -> None:
    client = TestClient(create_app())

    with client.websocket_connect("/ws/events") as websocket:
        assert websocket.receive_json()["mission"]["state"] == "IDLE"
        initial_progress = websocket.receive_json()
        assert initial_progress["type"] == "progress.summary"
        assert initial_progress["summary"]["status"] == "idle"

        assert client.post("/api/mission/start", json={"area": "시험 관로"}).status_code == 200
        started_messages = [websocket.receive_json() for _ in range(4)]
        assert any(
            message.get("type") == "mission.snapshot"
            and message["mission"]["state"] == "RUNNING"
            for message in started_messages
        )

        assert client.post(
            "/api/mission/blocked",
            json={"reason": "좌우 공간 부족", "retryCount": 3},
        ).status_code == 200
        blocked_messages = [websocket.receive_json() for _ in range(6)]
        assert any(
            message.get("type") == "agent.event"
            and message["event"]["category"] == "SAFETY"
            for message in blocked_messages
        )
        assert any(
            message.get("type") == "mission.snapshot"
            and message["mission"]["state"] == "FAILED_BLOCKED"
            for message in blocked_messages
        )


def test_complete_and_reset_endpoints_drive_completion_modal_state() -> None:
    client = TestClient(create_app())
    client.post("/api/mission/start", json={"area": "원통형 시험 관로"})

    completed = client.post("/api/mission/complete")

    assert completed.status_code == 200
    assert completed.json()["state"] == "COMPLETED"
    assert completed.json()["distanceM"] is None
    assert completed.json()["batteryPercent"] is None
    assert completed.json()["reportAvailable"] is False
    assert client.post("/api/mission/start", json={"area": "다른 관로"}).status_code == 409

    reset = client.post("/api/mission/reset")
    assert reset.status_code == 200
    assert reset.json()["state"] == "IDLE"
