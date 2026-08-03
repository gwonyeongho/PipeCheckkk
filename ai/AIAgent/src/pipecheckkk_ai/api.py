from __future__ import annotations

import asyncio
import os
import warnings
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from typing import AsyncIterator, Callable, Literal
from urllib.request import urlopen

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import Field

from pipecheckkk_ai.agent import IntegratedAgent
from pipecheckkk_ai.command.bridge import CommandBridge
from pipecheckkk_ai.command.edge_client import HttpEdgeClient
from pipecheckkk_ai.control import DriveController
from pipecheckkk_ai.decision.qwen2_5_vl_3b_instruct_awq.adapter import (
    Qwen25Vl3BAwqProvider,
)
from pipecheckkk_ai.local_planner import LocalFreeSpacePlanner
from pipecheckkk_ai.model_registry import get_model_spec, model_files_present
from pipecheckkk_ai.models import (
    ActiveModelStatus,
    AgentDecision,
    AgentEvent,
    ApiModel,
    CameraDriveStepResult,
    CommandBridgeStatus,
    DriveCommand,
    DriveObservation,
    DriveStatus,
    MissionState,
    MissionSnapshot,
    ModelRuntimeStatus,
    ProgressAnnouncement,
    TelemetryObservation,
)
from pipecheckkk_ai.perception.base import PerceptionProvider
from pipecheckkk_ai.perception.registry import create_perception_provider
from pipecheckkk_ai.progress_summary import (
    ProgressAnnouncementProvider,
    ProgressAnnouncementService,
    ProgressEventDetector,
)
from pipecheckkk_ai.perception.yolo import (
    UltralyticsYoloDetector,
    YoloDetector,
    YoloPipeline,
    YoloStreamProducer,
    fuse_yolo_with_depth,
)
from pipecheckkk_ai_v2.policy import NavigationPolicyV2
from pipecheckkk_ai_v2.router import (
    NavigationRouter,
    NavigationStatus,
    NavigationVersion,
)
from pipecheckkk_ai_v3.adapter import CameraUltrasonicPlannerV3
from pipecheckkk_ai_v4.adapter import ReferenceDetourPlannerV4


class StartMissionRequest(ApiModel):
    area: str


class BlockedMissionRequest(ApiModel):
    reason: str
    retry_count: int


class CameraStepRequest(ApiModel):
    snapshot_url: str = "http://192.168.100.246:8081/snapshot.jpg"
    ultrasonic_distance_m: float | None = None


class NavigationVersionRequest(ApiModel):
    version: NavigationVersion


class NavigationStatusResponse(ApiModel):
    active_version: NavigationVersion
    v1_available: bool
    v2_available: bool
    v3_available: bool
    v4_available: bool
    v1_label: str
    v2_label: str
    v3_label: str
    v4_label: str


class DefectProgressRequest(ApiModel):
    event_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    mission_id: str = Field(min_length=1, max_length=64, pattern=r"^mission-[A-Za-z0-9]+$")
    defect_type: Literal[
        "CRACK",
        "DEBRIS",
        "ROOT",
        "BLOCKAGE",
        "SURFACE_DAMAGE",
        "OTHER",
    ]
    confidence: float = Field(ge=0, le=1)
    location_m: float = Field(ge=0, le=10000)


class UnavailableProgressProvider:
    loaded = False

    def generate_progress_announcement(self, **_kwargs):
        raise RuntimeError("Qwen progress provider is not configured")


def navigation_status_response(status: NavigationStatus) -> NavigationStatusResponse:
    return NavigationStatusResponse(
        active_version=status.active_version,
        v1_available=status.v1_available,
        v2_available=status.v2_available,
        v3_available=status.v3_available,
        v4_available=status.v4_available,
        v1_label=status.v1_label,
        v2_label=status.v2_label,
        v3_label=status.v3_label,
        v4_label=status.v4_label,
    )


def fetch_snapshot(url: str) -> bytes:
    if not url.startswith(("http://", "https://")):
        raise ValueError("snapshot URL must use http or https")
    with urlopen(url, timeout=3) as response:  # noqa: S310 - operator camera URL
        image = response.read(5_000_001)
    if not image or len(image) > 5_000_000:
        raise ValueError("snapshot is empty or exceeds 5 MB")
    return image


class EventHub:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, object]]] = set()

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[dict[str, object]]]:
        queue = self.subscribe_now()
        try:
            yield queue
        finally:
            self.unsubscribe(queue)

    def subscribe_now(self) -> asyncio.Queue[dict[str, object]]:
        queue: asyncio.Queue[dict[str, object]] = asyncio.Queue(maxsize=100)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, object]]) -> None:
        self._subscribers.discard(queue)

    def publish(self, payload: dict[str, object]) -> None:
        for queue in tuple(self._subscribers):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(payload)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)


def _dump(model: ApiModel) -> dict[str, object]:
    return model.model_dump(mode="json", by_alias=True)


async def stream_events(
    websocket: WebSocket,
    agent: IntegratedAgent,
    hub: EventHub,
    progress_service: ProgressAnnouncementService | None = None,
) -> None:
    await websocket.accept()
    mission_snapshot = agent.snapshot.model_copy(deep=True)
    progress_snapshot = (
        progress_service.current.model_copy(deep=True)
        if progress_service is not None
        else None
    )
    queue = hub.subscribe_now()
    try:
        await websocket.send_json(
            {"type": "mission.snapshot", "mission": _dump(mission_snapshot)}
        )
        if progress_snapshot is not None:
            await websocket.send_json(
                {"type": "progress.summary", "summary": _dump(progress_snapshot)}
            )
        while True:
            event_task = asyncio.create_task(queue.get())
            receive_task = asyncio.create_task(websocket.receive())
            done, pending = await asyncio.wait(
                {event_task, receive_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

            if receive_task in done:
                message = receive_task.result()
                if message["type"] == "websocket.disconnect":
                    return
            if event_task in done:
                await websocket.send_json(event_task.result())
    except (WebSocketDisconnect, asyncio.CancelledError):
        return
    finally:
        hub.unsubscribe(queue)


def create_app(
    agent: IntegratedAgent | None = None,
    *,
    perception_provider: PerceptionProvider | None = None,
    yolo_detector: YoloDetector | None = None,
    yolo_pipeline: YoloPipeline | None = None,
    snapshot_fetcher: Callable[[str], bytes] | None = None,
    command_bridge: CommandBridge | None = None,
    auto_drive_loop: bool = False,
    preload_perception: bool = False,
    navigation_router: NavigationRouter | None = None,
    progress_provider: ProgressAnnouncementProvider | None = None,
    drive_loop_interval_s: float = 0.10,
    drive_snapshot_url: str = "http://192.168.100.246:8081/snapshot.jpg",
    yolo_stream_fps: float = 20.0,
) -> FastAPI:
    if yolo_detector is not None and yolo_pipeline is not None:
        raise ValueError("inject either yolo_detector or yolo_pipeline, not both")
    mission_agent = agent or IntegratedAgent()
    active_perception = perception_provider or create_perception_provider("depth-freespace")
    active_snapshot_fetcher = snapshot_fetcher or fetch_snapshot
    active_yolo_pipeline = yolo_pipeline or YoloPipeline(
        yolo_detector
        or UltralyticsYoloDetector(
            model=os.environ.get("PIPECHECKKK_YOLO_MODEL", "models/yolo11n.pt")
        )
    )
    active_yolo_producer = YoloStreamProducer(
        active_yolo_pipeline,
        active_snapshot_fetcher,
        drive_snapshot_url,
        target_fps=yolo_stream_fps,
    )
    drive_controller = DriveController()
    local_planner = LocalFreeSpacePlanner()
    active_navigation = navigation_router or NavigationRouter(v1=local_planner, v2=None)
    drive_status = DriveStatus(
        loop_mode="continuous" if auto_drive_loop and command_bridge is not None else "manual-step",
        control_mode="real-motor" if command_bridge is not None else "simulation-no-motor",
        decision_model=active_navigation.decision_model,
    )
    hub = EventHub()
    active_progress_provider = progress_provider or UnavailableProgressProvider()

    async def publish_progress(announcement: ProgressAnnouncement) -> None:
        hub.publish({"type": "progress.summary", "summary": _dump(announcement)})

    progress_service = ProgressAnnouncementService(
        provider=active_progress_provider,
        publisher=publish_progress,
    )
    progress_detector = ProgressEventDetector()
    app = FastAPI(title="PipeCheckkk Integrated Agent", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:3000",
            "http://localhost:3000",
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.agent = mission_agent
    app.state.event_hub = hub
    app.state.drive_controller = drive_controller
    app.state.local_planner = local_planner
    app.state.navigation_router = active_navigation
    app.state.perception_provider = active_perception
    app.state.yolo_pipeline = active_yolo_pipeline
    app.state.yolo_stream_producer = active_yolo_producer
    app.state.command_bridge = command_bridge
    app.state.autonomy_task = None
    app.state.heartbeat_task = None
    app.state.perception_loaded = False
    app.state.progress_service = progress_service
    app.state.progress_detector = progress_detector
    app.state.progress_tasks = {}
    app.state.progress_defect_ids = set()
    app.state.progress_defect_last_accepted = 0.0
    app.state.progress_trusted_hosts = {
        host.strip()
        for host in os.environ.get(
            "PIPECHECKKK_PROGRESS_TRUSTED_HOSTS",
            "127.0.0.1,::1,testclient",
        ).split(",")
        if host.strip()
    }

    @app.on_event("startup")
    async def preload_active_perception() -> None:
        if not preload_perception:
            return
        load_perception = getattr(active_perception, "load", None)
        if callable(load_perception):
            await asyncio.to_thread(load_perception)
        app.state.perception_loaded = True

    def publish_new_events(start_index: int, snapshot: MissionSnapshot) -> None:
        for event in mission_agent.events[start_index:]:
            hub.publish({"type": "agent.event", "event": _dump(event)})
        hub.publish({"type": "mission.snapshot", "mission": _dump(snapshot)})

    def schedule_progress_event(event, snapshot: MissionSnapshot) -> bool:
        generation_token = progress_service.generation_token
        current_epoch_tasks = sum(
            1
            for task, token in app.state.progress_tasks.items()
            if token == generation_token and not task.done()
        )
        if current_epoch_tasks >= 4:
            return False
        task = asyncio.create_task(
            progress_service.generate(
                event,
                mission_id=snapshot.mission_id,
                mission_state=snapshot.state,
                generation_token=generation_token,
            )
        )
        app.state.progress_tasks[task] = generation_token
        task.add_done_callback(app.state.progress_tasks.pop)
        return True

    def observe_progress_drive(perception, plan) -> None:
        event = progress_detector.observe_drive(
            path_blocked_probability=perception.path_blocked_probability,
            safe_for_control=perception.safe_for_control,
            plan_action=plan.action,
            steering=plan.steering,
        )
        if event is not None:
            schedule_progress_event(event, mission_agent.snapshot)

    async def analyze_frame(image_bytes: bytes):
        """Depth is authoritative; optional YOLO failures never fail control."""
        perception = await asyncio.to_thread(active_perception.analyze, image_bytes)
        try:
            yolo_frame = await asyncio.to_thread(active_yolo_pipeline.process, image_bytes)
        except Exception as error:
            hub.publish({"type": "yolo.detection", "available": False, "error": str(error)})
            return perception
        hub.publish(
            {
                "type": "yolo.detection",
                "available": True,
                "result": yolo_frame.result.model_dump(mode="json", by_alias=True),
            }
        )
        if active_navigation.active_version is NavigationVersion.V3:
            return perception
        return fuse_yolo_with_depth(perception, yolo_frame.result)

    async def run_heartbeat_loop() -> None:
        assert command_bridge is not None
        while mission_agent.snapshot.state.value == "RUNNING" and command_bridge.status.armed:
            try:
                await asyncio.to_thread(command_bridge.heartbeat)
            except RuntimeError as error:
                if mission_agent.snapshot.state.value == "RUNNING":
                    event_index = len(mission_agent.events)
                    failed = mission_agent.fail_system(f"Edge heartbeat 실패: {error}")
                    await progress_service.invalidate(
                        mission_id=failed.mission_id,
                        mission_state=failed.state,
                    )
                    publish_new_events(event_index, failed)
                break
            await asyncio.sleep(0.20)

    async def run_autonomy_loop() -> None:
        assert command_bridge is not None
        while mission_agent.snapshot.state.value == "RUNNING":
            try:
                health_payload = await asyncio.to_thread(command_bridge.health)
                raw_distance = health_payload.get("frontDistanceM")
                distance_m = (
                    float(raw_distance)
                    if isinstance(raw_distance, (int, float))
                    else None
                )
                image_bytes = await asyncio.to_thread(
                    active_snapshot_fetcher,
                    drive_snapshot_url,
                )
                perception = await analyze_frame(image_bytes)
                observation = DriveObservation(
                    center_error=perception.center_error,
                    perception_confidence=perception.confidence,
                    frame_age_s=0.0,
                    ultrasonic_distance_m=distance_m,
                    perception_model=perception.model_name,
                )
                plan = active_navigation.plan(
                    perception,
                    ultrasonic_distance_m=distance_m,
                )
                mission_agent.snapshot.agent_action = plan.action
                mission_agent.snapshot.agent_reason = plan.reason
                command = drive_controller.compute_local_plan(
                    observation,
                    plan,
                    decision_model=active_navigation.decision_model,
                )
                command.control_mode = "real-motor"
                await asyncio.to_thread(command_bridge.heartbeat)
                ack = await asyncio.to_thread(command_bridge.dispatch, command)
                drive_status.perception_model = perception.model_name
                drive_status.decision_model = active_navigation.decision_model
                drive_status.latest_observation = observation.model_copy(deep=True)
                drive_status.latest_perception = perception.model_copy(deep=True)
                drive_status.latest_plan = plan.model_copy(deep=True)
                drive_status.latest_command = command.model_copy(deep=True)
                observe_progress_drive(perception, plan)
                hub.publish(
                    {
                        "type": "perception.result",
                        "perception": _dump(perception),
                        "observation": _dump(observation),
                    }
                )
                hub.publish({"type": "planner.decision", "plan": _dump(plan)})
                hub.publish({"type": "drive.command", "command": _dump(command)})
                hub.publish({"type": "edge.ack", "ack": _dump(ack)})
                hub.publish(
                    {"type": "mission.snapshot", "mission": _dump(mission_agent.snapshot)}
                )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                try:
                    await asyncio.to_thread(command_bridge.stop_and_disarm, "AUTONOMY_LOOP_FAILED")
                except Exception:
                    pass
                if mission_agent.snapshot.state.value == "RUNNING":
                    event_index = len(mission_agent.events)
                    failed = mission_agent.fail_system(f"자동주행 루프 실패: {error}")
                    await progress_service.invalidate(
                        mission_id=failed.mission_id,
                        mission_state=failed.state,
                    )
                    publish_new_events(event_index, failed)
                break
            await asyncio.sleep(drive_loop_interval_s)

    async def stop_autonomy_loop() -> None:
        tasks = [app.state.autonomy_task, app.state.heartbeat_task]
        app.state.autonomy_task = None
        app.state.heartbeat_task = None
        for task in tasks:
            if task is None:
                continue
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    @app.on_event("shutdown")
    async def shutdown_autonomy() -> None:
        await asyncio.to_thread(active_yolo_producer.stop)
        await stop_autonomy_loop()
        if command_bridge is not None and command_bridge.status.armed:
            try:
                await asyncio.to_thread(command_bridge.stop_and_disarm, "SERVER_SHUTDOWN")
            except Exception:
                pass


    @app.get("/health")
    async def health() -> dict[str, object]:
        return {
            "ok": True,
            "service": "pipecheckkk-ai",
            "controlMode": "real-motor" if command_bridge else "simulation-no-motor",
        }

    @app.get("/api/mission", response_model=MissionSnapshot)
    async def mission() -> MissionSnapshot:
        return mission_agent.snapshot.model_copy(deep=True)

    @app.get("/api/logs", response_model=list[AgentEvent])
    async def logs() -> list[AgentEvent]:
        return [event.model_copy(deep=True) for event in mission_agent.events]

    @app.get("/api/progress-summary", response_model=ProgressAnnouncement)
    async def progress_summary() -> ProgressAnnouncement:
        return progress_service.current.model_copy(deep=True)

    @app.post("/api/progress-summary/defect", response_model=None)
    async def report_progress_defect(
        http_request: Request,
        request: DefectProgressRequest,
    ) -> JSONResponse:
        client_host = http_request.client.host if http_request.client is not None else ""
        if client_host not in app.state.progress_trusted_hosts:
            raise HTTPException(status_code=403, detail="신뢰된 local Dashboard 요청만 허용됩니다.")
        snapshot = mission_agent.snapshot
        if snapshot.state is not MissionState.RUNNING or snapshot.mission_id is None:
            raise HTTPException(
                status_code=409,
                detail="진행 중인 임무에서 확정된 결함만 보고할 수 있습니다.",
            )
        if request.mission_id != snapshot.mission_id:
            raise HTTPException(status_code=409, detail="현재 임무와 결함 event의 임무가 다릅니다.")
        if request.event_id in app.state.progress_defect_ids:
            return JSONResponse(status_code=200, content={"accepted": False})
        now = monotonic()
        if now - app.state.progress_defect_last_accepted < 1.0:
            raise HTTPException(status_code=429, detail="결함 안내 요청이 너무 빠릅니다.")
        event = progress_detector.report_defect(
            defect_type=request.defect_type,
            confidence=request.confidence,
            location_m=request.location_m,
        )
        if not schedule_progress_event(event, snapshot):
            raise HTTPException(status_code=429, detail="Qwen 안내 작업 대기열이 가득 찼습니다.")
        app.state.progress_defect_ids.add(request.event_id)
        app.state.progress_defect_last_accepted = now
        return JSONResponse(status_code=202, content={"accepted": True})

    @app.get("/api/models", response_model=ActiveModelStatus)
    async def models() -> ActiveModelStatus:
        perception = get_model_spec("depth-anything-v2-small")
        decision = get_model_spec("qwen2.5-vl-3b-instruct-awq")
        return ActiveModelStatus(
            perception=ModelRuntimeStatus(
                name=perception.name,
                role=perception.role.value,
                repo_id=perception.repo_id,
                runtime=perception.runtime,
                downloaded=model_files_present(perception.name),
                loaded=app.state.perception_loaded,
                note="단안 상대 깊이로 좌·중·우 자유공간과 장애물 위험을 계산합니다.",
            ),
            decision=ModelRuntimeStatus(
                name=decision.name,
                role=decision.role.value,
                repo_id=decision.repo_id,
                runtime=decision.runtime,
                downloaded=model_files_present(decision.name),
                loaded=bool(getattr(active_progress_provider, "loaded", False)),
                note="모호한 장애물 이벤트에서만 lazy-load하는 4-bit AWQ 모델입니다.",
            ),
        )

    @app.get("/api/drive", response_model=DriveStatus)
    async def drive() -> DriveStatus:
        return drive_status.model_copy(deep=True)

    @app.get("/api/navigation", response_model=NavigationStatusResponse)
    async def navigation_status() -> NavigationStatusResponse:
        return navigation_status_response(active_navigation.status())

    @app.put("/api/navigation", response_model=NavigationStatusResponse)
    async def select_navigation(request: NavigationVersionRequest) -> NavigationStatusResponse:
        if mission_agent.snapshot.state.value != "IDLE":
            raise HTTPException(
                status_code=409,
                detail="주행 버전은 임무 시작 전에만 변경할 수 있습니다.",
            )
        try:
            status = active_navigation.select(request.version)
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        drive_status.decision_model = active_navigation.decision_model
        drive_status.latest_plan = None
        drive_status.latest_command = None
        hub.publish(
            {
                "type": "navigation.version",
                "navigation": navigation_status_response(status).model_dump(
                    mode="json", by_alias=True
                ),
            }
        )
        return navigation_status_response(status)

    @app.get("/api/vision/yolo")
    async def yolo_status():
        return active_yolo_pipeline.status()

    @app.get("/api/vision/yolo-stream.mjpg")
    async def yolo_stream(once: bool = False) -> StreamingResponse:
        async def frames():
            active_yolo_producer.start()
            sequence = 0
            while True:
                item = await asyncio.to_thread(
                    active_yolo_producer.wait_for_frame,
                    after_sequence=sequence,
                    timeout=1.0,
                )
                if item is None:
                    if once:
                        return
                    continue
                sequence, jpeg = item
                yield (
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(jpeg)).encode("ascii")
                    + b"\r\n\r\n"
                    + jpeg
                    + b"\r\n"
                )
                if once:
                    return

        return StreamingResponse(
            frames(),
            media_type="multipart/x-mixed-replace; boundary=frame",
        )

    @app.get("/api/edge", response_model=CommandBridgeStatus)
    async def edge_status() -> CommandBridgeStatus:
        if command_bridge is None:
            return CommandBridgeStatus(control_mode="simulation-no-motor")
        return command_bridge.status.model_copy(deep=True)

    @app.post("/api/drive/step", response_model=DriveCommand)
    async def drive_step(observation: DriveObservation) -> DriveCommand:
        if mission_agent.snapshot.state.value != "RUNNING":
            raise HTTPException(status_code=409, detail="진행 중인 임무에서만 주행할 수 있습니다.")
        command = drive_controller.compute(observation, dt_s=0.1)
        if command_bridge is not None:
            command.control_mode = "real-motor"
            command_bridge.heartbeat()
            ack = command_bridge.dispatch(command)
            hub.publish({"type": "edge.ack", "ack": _dump(ack)})
        drive_status.latest_observation = observation.model_copy(deep=True)
        drive_status.latest_command = command.model_copy(deep=True)
        hub.publish({"type": "drive.command", "command": _dump(command)})
        return command

    @app.post("/api/drive/camera-step", response_model=CameraDriveStepResult)
    async def camera_drive_step(request: CameraStepRequest) -> CameraDriveStepResult:
        if mission_agent.snapshot.state.value != "RUNNING":
            raise HTTPException(status_code=409, detail="진행 중인 임무에서만 주행할 수 있습니다.")
        try:
            image_bytes = await asyncio.to_thread(
                active_snapshot_fetcher,
                request.snapshot_url,
            )
            perception = await analyze_frame(image_bytes)
        except Exception as error:
            raise HTTPException(status_code=503, detail=f"카메라 인식 실패: {error}") from error

        observation = DriveObservation(
            center_error=perception.center_error,
            perception_confidence=perception.confidence,
            frame_age_s=0.0,
            ultrasonic_distance_m=request.ultrasonic_distance_m,
            perception_model=perception.model_name,
        )
        plan = active_navigation.plan(
            perception,
            ultrasonic_distance_m=request.ultrasonic_distance_m,
        )
        command = drive_controller.compute_local_plan(
            observation,
            plan,
            decision_model=active_navigation.decision_model,
        )
        if command_bridge is not None:
            command.control_mode = "real-motor"
            command_bridge.heartbeat()
            ack = command_bridge.dispatch(command)
            hub.publish({"type": "edge.ack", "ack": _dump(ack)})
        drive_status.perception_model = perception.model_name
        drive_status.decision_model = active_navigation.decision_model
        drive_status.latest_observation = observation.model_copy(deep=True)
        drive_status.latest_perception = perception.model_copy(deep=True)
        drive_status.latest_plan = plan.model_copy(deep=True)
        drive_status.latest_command = command.model_copy(deep=True)
        observe_progress_drive(perception, plan)
        hub.publish(
            {
                "type": "perception.result",
                "perception": _dump(perception),
                "observation": _dump(observation),
            }
        )
        hub.publish({"type": "planner.decision", "plan": _dump(plan)})
        hub.publish({"type": "drive.command", "command": _dump(command)})
        return CameraDriveStepResult(perception=perception, command=command)

    @app.post("/api/mission/start", response_model=MissionSnapshot)
    async def start_mission(request: StartMissionRequest) -> MissionSnapshot:
        if mission_agent.snapshot.state.value != "IDLE":
            raise HTTPException(
                status_code=409,
                detail="새 임무를 시작하려면 현재 임무를 먼저 초기화해야 합니다.",
            )
        active_navigation.reset()
        progress_detector.reset()
        app.state.progress_defect_ids.clear()
        app.state.progress_defect_last_accepted = 0.0
        event_index = len(mission_agent.events)
        snapshot = mission_agent.start_mission(request.area)
        if command_bridge is not None:
            assert snapshot.mission_id is not None
            try:
                load_perception = getattr(active_perception, "load", None)
                if callable(load_perception):
                    await asyncio.to_thread(load_perception)
                    app.state.perception_loaded = True
                command_bridge.arm(snapshot.mission_id)
            except RuntimeError as error:
                try:
                    command_bridge.stop_and_disarm("EDGE_PREFLIGHT_FAILED")
                except RuntimeError:
                    pass
                failed = mission_agent.fail_system(str(error))
                await progress_service.invalidate(
                    mission_id=failed.mission_id,
                    mission_state=failed.state,
                )
                publish_new_events(0, failed)
                raise HTTPException(
                    status_code=503,
                    detail=f"Edge 안전 점검 실패: {error}",
                ) from error
            mission_agent.snapshot.control_mode = "real-motor"
            snapshot.control_mode = "real-motor"
            drive_status.control_mode = "real-motor"
            app.state.heartbeat_task = asyncio.create_task(run_heartbeat_loop())
        publish_new_events(event_index, snapshot)
        if auto_drive_loop and command_bridge is not None:
            app.state.autonomy_task = asyncio.create_task(run_autonomy_loop())
        return snapshot

    @app.post("/api/mission/telemetry", response_model=AgentDecision)
    async def telemetry(observation: TelemetryObservation) -> AgentDecision:
        event_index = len(mission_agent.events)
        try:
            decision = mission_agent.evaluate_telemetry(observation)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        publish_new_events(event_index, mission_agent.snapshot)
        if decision.mission_state is MissionState.FAILED_BLOCKED:
            snapshot = mission_agent.snapshot
            await progress_service.invalidate(
                mission_id=snapshot.mission_id,
                mission_state=snapshot.state,
            )
            progress_event = progress_detector.observe_mission(
                mission_state=snapshot.state,
                reason=decision.reason,
            )
            if progress_event is not None:
                schedule_progress_event(progress_event, snapshot)
        return decision

    @app.post("/api/mission/blocked", response_model=MissionSnapshot)
    async def blocked(request: BlockedMissionRequest) -> MissionSnapshot:
        event_index = len(mission_agent.events)
        try:
            snapshot = mission_agent.fail_blocked(request.reason, request.retry_count)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        await stop_autonomy_loop()
        if command_bridge is not None:
            command_bridge.stop_and_disarm("MISSION_BLOCKED")
        await progress_service.invalidate(
            mission_id=snapshot.mission_id,
            mission_state=snapshot.state,
        )
        publish_new_events(event_index, snapshot)
        progress_event = progress_detector.observe_mission(
            mission_state=snapshot.state,
            reason=request.reason,
        )
        if progress_event is not None:
            schedule_progress_event(progress_event, snapshot)
        return snapshot

    @app.post("/api/mission/complete", response_model=MissionSnapshot)
    async def complete() -> MissionSnapshot:
        event_index = len(mission_agent.events)
        try:
            snapshot = mission_agent.complete_mission()
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        await stop_autonomy_loop()
        if command_bridge is not None:
            command_bridge.stop_and_disarm("MISSION_COMPLETED")
        await progress_service.invalidate(
            mission_id=snapshot.mission_id,
            mission_state=snapshot.state,
        )
        publish_new_events(event_index, snapshot)
        return snapshot

    @app.post("/api/mission/reset", response_model=MissionSnapshot)
    async def reset() -> MissionSnapshot:
        await stop_autonomy_loop()
        try:
            snapshot = mission_agent.reset()
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        progress_detector.reset()
        app.state.progress_defect_ids.clear()
        app.state.progress_defect_last_accepted = 0.0
        await progress_service.reset()
        hub.publish({"type": "mission.snapshot", "mission": _dump(snapshot)})
        return snapshot

    @app.websocket("/ws/events")
    async def events(websocket: WebSocket) -> None:
        await stream_events(websocket, mission_agent, hub, progress_service)

    return app


def create_runtime_app() -> FastAPI:
    edge_url = os.environ.get("PIPECHECKKK_EDGE_URL", "").strip()
    edge_token = os.environ.get("PIPECHECKKK_EDGE_TOKEN", "").strip()
    if bool(edge_url) != bool(edge_token):
        raise RuntimeError(
            "PIPECHECKKK_EDGE_URL and PIPECHECKKK_EDGE_TOKEN must be configured together"
        )
    bridge = (
        CommandBridge(HttpEdgeClient(edge_url, edge_token))
        if edge_url and edge_token
        else None
    )
    v2_weight = Path(
        os.environ.get(
            "PIPECHECKKK_NAVIGATION_V2_MODEL",
            "models/navigation-v2/navigation_policy.pt",
        )
    ).expanduser()
    requested_navigation = NavigationVersion(
        os.environ.get("PIPECHECKKK_NAVIGATION_VERSION", "v1").strip().lower()
    )
    v2_policy = None
    if v2_weight.is_file():
        try:
            from pipecheckkk_ai_v2.neural import TorchPolicyPredictor

            v2_policy = NavigationPolicyV2(
                predictor=TorchPolicyPredictor.from_file(v2_weight),
                model_name=v2_weight.stem,
            )
        except Exception as error:
            warnings.warn(
                f"V2 navigation model could not be loaded; V1 remains available: {error}",
                RuntimeWarning,
                stacklevel=2,
            )
    if requested_navigation is NavigationVersion.V2 and v2_policy is None:
        if not v2_weight.is_file():
            warnings.warn(
                f"V2 navigation model is missing at {v2_weight}; starting with V1.",
                RuntimeWarning,
                stacklevel=2,
            )
        requested_navigation = NavigationVersion.V1
    navigation_router = NavigationRouter(
        v1=LocalFreeSpacePlanner(),
        v2=v2_policy,
        v3=CameraUltrasonicPlannerV3(),
        v4=ReferenceDetourPlannerV4(),
        initial=requested_navigation,
    )
    return create_app(
        command_bridge=bridge,
        navigation_router=navigation_router,
        progress_provider=Qwen25Vl3BAwqProvider(),
        auto_drive_loop=bridge is not None,
        preload_perception=True,
        drive_snapshot_url=os.environ.get(
            "PIPECHECKKK_CAMERA_SNAPSHOT_URL",
            "http://192.168.100.246:8081/snapshot.jpg",
        ),
    )


app = create_runtime_app()
