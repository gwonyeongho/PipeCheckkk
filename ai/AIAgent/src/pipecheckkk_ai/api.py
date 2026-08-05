from __future__ import annotations

import asyncio
import logging
import math
import os
from contextlib import asynccontextmanager
from time import monotonic
from typing import AsyncIterator, Callable, Literal
from urllib.request import urlopen

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import Field

from pipecheckkk_ai.agent import IntegratedAgent
from pipecheckkk_ai.command.bridge import CommandBridge
from pipecheckkk_ai.command.edge_client import HttpEdgeClient
from pipecheckkk_ai.control import DriveController
from pipecheckkk_ai.decision.qwen2_5_vl_3b_instruct_awq.adapter import (
    Qwen25Vl3BAwqProvider,
)
from pipecheckkk_ai.local_planner import LocalFreeSpacePlanner
from pipecheckkk_ai.navigation import (
    NavigationRouter,
    NavigationStatus,
    NavigationVersion,
)
from pipecheckkk_ai.model_registry import get_model_spec, model_files_present
from pipecheckkk_ai.models import (
    ActiveModelStatus,
    AgentDecision,
    AgentEvent,
    ApiModel,
    CommandBridgeStatus,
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


LOGGER = logging.getLogger(__name__)


def _parse_front_distance(raw_distance: object) -> float | None:
    if raw_distance is None:
        return None
    if not isinstance(raw_distance, (int, float)) or isinstance(raw_distance, bool):
        raise RuntimeError("invalid ultrasonic distance from Pi Edge")
    distance_m = float(raw_distance)
    if not math.isfinite(distance_m) or distance_m < 0.0:
        raise RuntimeError("invalid ultrasonic distance from Pi Edge")
    return distance_m


def _validate_v2_imu_status(imu_status: dict[str, object]) -> None:
    expected = {
        "yawStepDeg": 10.0,
        "yawLimitDeg": 35.0,
        "pitchStopDeg": 35.0,
        "warningPitchDeg": 34.0,
        "rollStopDeg": 45.0,
    }
    for key, required in expected.items():
        value = imu_status.get(key)
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            or float(value) != required
        ):
            raise RuntimeError("Pi Edge violates the fixed V2 IMU contract")


class StartMissionRequest(ApiModel):
    area: str


class BlockedMissionRequest(ApiModel):
    reason: str
    retry_count: int


class NavigationStatusResponse(ApiModel):
    active_version: NavigationVersion = NavigationVersion.V2
    label: str = "V2 Depth + Pi IMU"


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
    return NavigationStatusResponse(active_version=status.active_version, label=status.label)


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
    snapshot_fetcher: Callable[[str], bytes] | None = None,
    command_bridge: CommandBridge | None = None,
    auto_drive_loop: bool = False,
    preload_perception: bool = False,
    preload_progress: bool = False,
    navigation_router: NavigationRouter | None = None,
    progress_provider: ProgressAnnouncementProvider | None = None,
    drive_loop_interval_s: float = 0.10,
    drive_snapshot_url: str = "http://192.168.100.246:8081/snapshot.jpg",
) -> FastAPI:
    mission_agent = agent or IntegratedAgent()
    active_perception = perception_provider or create_perception_provider()
    active_snapshot_fetcher = snapshot_fetcher or fetch_snapshot
    drive_controller = DriveController()
    local_planner = LocalFreeSpacePlanner()
    active_navigation = navigation_router or NavigationRouter(base=local_planner)
    drive_status = DriveStatus(
        loop_mode="continuous" if auto_drive_loop and command_bridge is not None else "manual-step",
        control_mode="real-motor" if command_bridge is not None else "simulation-no-motor",
        decision_model=active_navigation.decision_model,
    )
    mission_agent.snapshot.control_mode = drive_status.control_mode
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
    async def preload_active_models() -> None:
        if preload_perception:
            load_perception = getattr(active_perception, "load", None)
            if callable(load_perception):
                await asyncio.to_thread(load_perception)
            app.state.perception_loaded = True
        if preload_progress:
            load_progress = getattr(active_progress_provider, "load", None)
            if callable(load_progress):
                await asyncio.to_thread(load_progress)

    def publish_new_events(start_index: int, snapshot: MissionSnapshot) -> None:
        added_count = mission_agent.event_cursor - start_index
        new_events = mission_agent.events[-added_count:] if added_count > 0 else []
        for event in new_events:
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
        """Run the V2-authoritative Depth Anything perception provider."""
        return await asyncio.to_thread(active_perception.analyze, image_bytes)

    async def run_heartbeat_loop() -> None:
        assert command_bridge is not None
        while mission_agent.snapshot.state.value == "RUNNING" and command_bridge.status.armed:
            try:
                await asyncio.to_thread(command_bridge.heartbeat)
            except RuntimeError as error:
                if mission_agent.snapshot.state.value == "RUNNING":
                    event_index = mission_agent.event_cursor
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
        perception_failure_count = 0
        while mission_agent.snapshot.state.value == "RUNNING":
            try:
                health_payload = await asyncio.to_thread(command_bridge.health)
                raw_distance = health_payload.get("frontDistanceM")
                distance_m = _parse_front_distance(raw_distance)
                imu_status: dict[str, object] | None = None
                if active_navigation.active_version is NavigationVersion.V2:
                    raw_imu = health_payload.get("imu")
                    if not isinstance(raw_imu, dict):
                        raise RuntimeError("Pi Edge did not return V2 IMU status")
                    imu_status = raw_imu
                    _validate_v2_imu_status(imu_status)
                    imu_phase = str(imu_status.get("phase", "UNAVAILABLE"))
                    hub.publish(
                        {
                            "type": "imu.status",
                            "missionId": mission_agent.snapshot.mission_id,
                            "imu": imu_status,
                        }
                    )
                    if imu_phase == "PIVOT_YAW":
                        mission_agent.snapshot.agent_action = "V2_YAW_STEP_WAIT"
                        mission_agent.snapshot.agent_reason = (
                            f"Pi가 yaw {imu_status.get('yawTargetDeg')}° target까지 "
                            "50 Hz로 제자리회전 중입니다."
                        )
                        hub.publish(
                            {"type": "mission.snapshot", "mission": _dump(mission_agent.snapshot)}
                        )
                        await asyncio.sleep(drive_loop_interval_s)
                        continue
                    if imu_phase in {"PITCH_LIMIT_REACHED", "ROLL_LIMIT_REACHED"}:
                        trigger = str(
                            imu_status.get("advanceLimitTrigger")
                            or ("ROLL" if imu_phase == "ROLL_LIMIT_REACHED" else "PITCH")
                        )
                        trigger_data = {
                            "trigger": trigger,
                            "pitchDeg": imu_status.get("pitchDeg"),
                            "rollDeg": imu_status.get("rollDeg"),
                            "pitchStopDeg": imu_status.get("pitchStopDeg"),
                            "rollStopDeg": imu_status.get("rollStopDeg"),
                        }
                        mission_agent.record_event(
                            "DECISION",
                            f"V2 경로 복귀 시작: {trigger}",
                            trigger_data,
                        )
                        imu_status = await asyncio.to_thread(command_bridge.start_imu_recovery)
                        mission_agent.snapshot.agent_action = "V2_LOCAL_RECOVERY"
                        limit_reason = "roll ±45°" if trigger == "ROLL" else "pitch ±35°"
                        mission_agent.snapshot.agent_reason = (
                            f"{limit_reason} 도달로 Pi yaw→roll→yaw 복귀 시작"
                        )
                        hub.publish(
                            {
                                "type": "imu.status",
                                "missionId": mission_agent.snapshot.mission_id,
                                "imu": imu_status,
                            }
                        )
                        await asyncio.sleep(drive_loop_interval_s)
                        continue
                    if imu_phase in {"PRIMARY_YAW", "ROLL_RECOVERY", "FINAL_YAW"}:
                        mission_agent.snapshot.agent_action = "V2_LOCAL_RECOVERY"
                        mission_agent.snapshot.agent_reason = f"Pi 50 Hz 자세 복귀 진행 중: {imu_phase}"
                        hub.publish(
                            {"type": "mission.snapshot", "mission": _dump(mission_agent.snapshot)}
                        )
                        await asyncio.sleep(drive_loop_interval_s)
                        continue
                    if imu_phase == "COMPLETED":
                        imu_status = await asyncio.to_thread(
                            command_bridge.recalibrate_imu_after_recovery,
                            100,
                        )
                        active_navigation.resume_v2_after_recovery()
                        mission_agent.snapshot.agent_action = "V2_NORMAL_CRUISE_RESUMED"
                        mission_agent.snapshot.agent_reason = (
                            "yaw→roll→yaw 원래 경로 복귀와 IMU 재기준 설정을 완료해 "
                            "정상 탐사주행을 재개합니다."
                        )
                        hub.publish(
                            {
                                "type": "imu.status",
                                "missionId": mission_agent.snapshot.mission_id,
                                "imu": imu_status,
                            }
                        )
                        hub.publish(
                            {"type": "mission.snapshot", "mission": _dump(mission_agent.snapshot)}
                        )
                        await asyncio.sleep(drive_loop_interval_s)
                        continue
                    if imu_phase in {"ERROR", "UNAVAILABLE", "UNCALIBRATED"}:
                        raise RuntimeError(f"V2 Pi IMU is not safe for control: {imu_phase}")
                    obstacle_preempted = active_navigation.should_preempt_v2_obstacle(distance_m)

                    if obstacle_preempted:
                        await asyncio.to_thread(
                            command_bridge.hold_stop,
                            "V2_ULTRASONIC_10CM_PREEMPT",
                        )
                        mission_agent.snapshot.agent_action = "V2_OBSTACLE_PRESTOP"
                        mission_agent.snapshot.agent_reason = (
                            f"전방 초음파 {distance_m:.3f}m가 0.10m 이하라 "
                            "Depth 분석 전에 먼저 정지합니다."
                        )
                        hub.publish(
                            {
                                "type": "mission.snapshot",
                                "mission": _dump(mission_agent.snapshot),
                            }
                        )
                    raw_yaw = imu_status.get("yawDeg")
                    yaw_deg = (
                        float(raw_yaw)
                        if isinstance(raw_yaw, (int, float)) and not isinstance(raw_yaw, bool)
                        else None
                    )
                    if (
                        not obstacle_preempted
                        and active_navigation.should_trigger_v2_yaw_drift_recovery(
                            yaw_deg,
                            imu_phase=imu_phase,
                        )
                    ):
                        await asyncio.to_thread(
                            command_bridge.hold_stop,
                            "V2_NORMAL_YAW_DRIFT_15DEG",
                        )
                        active_navigation.begin_v2_yaw_drift_recovery()
                        mission_agent.record_event(
                            "DECISION",
                            "V2 정상주행 yaw 편차 경로 복귀 시작",
                            {
                                "yawDeg": yaw_deg,
                                "yawDriftTriggerDeg": 15.0,
                                "reference": "MISSION_START_CALIBRATION",
                            },
                        )
                        imu_status = await asyncio.to_thread(command_bridge.start_imu_recovery)
                        mission_agent.snapshot.agent_action = "V2_YAW_DRIFT_RECOVERY"
                        mission_agent.snapshot.agent_reason = (
                            f"Mission 시작 기준 yaw에서 {yaw_deg:.2f}° 편차가 발생해 "
                            "yaw→roll→yaw 경로 복귀를 시작합니다."
                        )
                        hub.publish(
                            {
                                "type": "imu.status",
                                "missionId": mission_agent.snapshot.mission_id,
                                "imu": imu_status,
                            }
                        )
                        hub.publish(
                            {"type": "mission.snapshot", "mission": _dump(mission_agent.snapshot)}
                        )
                        await asyncio.sleep(drive_loop_interval_s)

                        continue
                try:
                    image_bytes = await asyncio.to_thread(
                        active_snapshot_fetcher,
                        drive_snapshot_url,

                    )
                    perception = await analyze_frame(image_bytes)
                except Exception as error:
                    perception_failure_count += 1
                    await asyncio.to_thread(
                        command_bridge.hold_stop,
                        "TRANSIENT_PERCEPTION_FAILURE",
                    )
                    hub.publish(
                        {
                            "type": "perception.retry",
                            "attempt": perception_failure_count,
                            "maxAttempts": 3,
                            "error": str(error),
                        }
                    )
                    if perception_failure_count < 3:
                        await asyncio.sleep(drive_loop_interval_s)
                        continue
                    raise RuntimeError(
                        "카메라/Depth 인식이 3회 연속 실패했습니다: "
                        f"{error}"
                    ) from error
                perception_failure_count = 0
                observation = DriveObservation(
                    center_error=perception.center_error,
                    perception_confidence=perception.confidence,
                    frame_age_s=0.0,
                    ultrasonic_distance_m=distance_m,
                    perception_model=perception.model_name,
                )
                if active_navigation.active_version is NavigationVersion.V2:
                    plan = active_navigation.plan(
                        perception,
                        ultrasonic_distance_m=distance_m,
                        imu_status=imu_status,
                    )
                else:
                    plan = active_navigation.plan(
                        perception,
                        ultrasonic_distance_m=distance_m,
                    )
                mission_agent.snapshot.agent_action = plan.action
                mission_agent.snapshot.agent_reason = plan.reason
                if plan.action.startswith("V2_YAW_STEP_") or plan.action in {
                    "V2_YAW_ASSESS",
                    "V2_DIRECTION_ASSESS",
                }:
                    if plan.action == "V2_DIRECTION_ASSESS":
                        await asyncio.to_thread(
                            command_bridge.hold_stop,
                            "V2_DIRECTION_ASSESS",
                        )
                    if plan.action in {"V2_YAW_STEP_LEFT", "V2_YAW_STEP_RIGHT"}:
                        direction = "LEFT" if plan.action.endswith("LEFT") else "RIGHT"
                        imu_status = await asyncio.to_thread(
                            command_bridge.start_imu_yaw_step,
                            direction,
                        )
                    drive_status.perception_model = perception.model_name
                    drive_status.decision_model = active_navigation.decision_model
                    drive_status.latest_observation = observation.model_copy(deep=True)
                    drive_status.latest_perception = perception.model_copy(deep=True)
                    drive_status.latest_plan = plan.model_copy(deep=True)
                    drive_status.latest_command = None
                    observe_progress_drive(perception, plan)
                    mission_id = mission_agent.snapshot.mission_id
                    hub.publish(
                        {
                            "type": "perception.result",
                            "missionId": mission_id,
                            "perception": _dump(perception),
                            "observation": _dump(observation),
                        }
                    )
                    hub.publish(
                        {"type": "planner.decision", "missionId": mission_id, "plan": _dump(plan)}
                    )
                    if imu_status is not None:
                        hub.publish(
                            {"type": "imu.status", "missionId": mission_id, "imu": imu_status}
                        )
                    hub.publish(
                        {"type": "mission.snapshot", "mission": _dump(mission_agent.snapshot)}
                    )
                    await asyncio.sleep(drive_loop_interval_s)
                    continue
                command = drive_controller.compute_local_plan(
                    observation,
                    plan,
                    decision_model=active_navigation.decision_model,
                )
                if (
                    plan.action == "V2_PITCH_ADVANCE"
                    and imu_status is not None
                    and imu_status.get("phase") in {"READY", "YAW_STEP_REACHED"}
                ):
                    imu_status = await asyncio.to_thread(command_bridge.start_imu_pitch_guard)
                    hub.publish(
                        {
                            "type": "imu.status",
                            "missionId": mission_agent.snapshot.mission_id,
                            "imu": imu_status,
                        }
                    )
                command.control_mode = "real-motor"
                ack = await asyncio.to_thread(command_bridge.dispatch, command)
                drive_status.perception_model = perception.model_name
                drive_status.decision_model = active_navigation.decision_model
                drive_status.latest_observation = observation.model_copy(deep=True)
                drive_status.latest_perception = perception.model_copy(deep=True)
                drive_status.latest_plan = plan.model_copy(deep=True)
                drive_status.latest_command = command.model_copy(deep=True)
                observe_progress_drive(perception, plan)
                mission_id = mission_agent.snapshot.mission_id
                hub.publish(
                    {
                        "type": "perception.result",
                        "missionId": mission_id,
                        "perception": _dump(perception),
                        "observation": _dump(observation),
                    }
                )
                hub.publish(
                    {"type": "planner.decision", "missionId": mission_id, "plan": _dump(plan)}
                )
                hub.publish(
                    {"type": "drive.command", "missionId": mission_id, "command": _dump(command)}
                )
                hub.publish({"type": "edge.ack", "ack": _dump(ack)})
                hub.publish(
                    {"type": "mission.snapshot", "mission": _dump(mission_agent.snapshot)}
                )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                LOGGER.exception("Autonomy loop failed; stopping and disarming the motor edge")
                try:
                    await asyncio.to_thread(command_bridge.stop_and_disarm, "AUTONOMY_LOOP_FAILED")
                except Exception:
                    pass
                if mission_agent.snapshot.state.value == "RUNNING":
                    event_index = mission_agent.event_cursor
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

    @app.get("/api/edge", response_model=CommandBridgeStatus)
    async def edge_status() -> CommandBridgeStatus:
        if command_bridge is None:
            return CommandBridgeStatus(control_mode="simulation-no-motor")
        return command_bridge.status.model_copy(deep=True)

    @app.post("/api/mission/start", response_model=MissionSnapshot)
    async def start_mission(request: StartMissionRequest) -> MissionSnapshot:
        if mission_agent.snapshot.state.value != "IDLE":
            raise HTTPException(
                status_code=409,
                detail="새 임무를 시작하려면 현재 임무를 먼저 초기화해야 합니다.",
            )
        active_navigation.reset()
        drive_controller.reset()
        progress_detector.reset()
        app.state.progress_defect_ids.clear()
        app.state.progress_defect_last_accepted = 0.0
        drive_status.latest_observation = None
        drive_status.latest_perception = None
        drive_status.latest_plan = None
        drive_status.latest_command = None
        event_index = mission_agent.event_cursor
        snapshot = mission_agent.start_mission(request.area)
        if command_bridge is not None:
            assert snapshot.mission_id is not None
            try:
                if active_navigation.active_version is NavigationVersion.V2:
                    imu_health = await asyncio.to_thread(command_bridge.health)
                    imu_payload = imu_health.get("imu")
                    if not isinstance(imu_payload, dict) or not bool(
                        imu_payload.get("available")
                    ):
                        raise RuntimeError("V2 requires an available Pi MPU6050 IMU")
                    _validate_v2_imu_status(imu_payload)
                load_perception = getattr(active_perception, "load", None)
                if callable(load_perception):
                    await asyncio.to_thread(load_perception)
                    app.state.perception_loaded = True
                if active_navigation.active_version is NavigationVersion.V2:
                    await asyncio.to_thread(command_bridge.calibrate_imu, 100)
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
        event_index = mission_agent.event_cursor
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
        event_index = mission_agent.event_cursor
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
        event_index = mission_agent.event_cursor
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
        if command_bridge is not None and command_bridge.status.armed:
            await asyncio.to_thread(command_bridge.stop_and_disarm, "MISSION_RESET")
        if (
            command_bridge is not None
            and active_navigation.active_version is NavigationVersion.V2
        ):
            try:
                await asyncio.to_thread(command_bridge.reset_imu)
            except RuntimeError as error:
                raise HTTPException(
                    status_code=503,
                    detail=f"V2 IMU 초기화 실패: {error}",
                ) from error
        if command_bridge is not None:
            command_bridge.reset_session()
        try:
            snapshot = mission_agent.reset()
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        active_navigation.reset()
        drive_controller.reset()
        progress_detector.reset()
        app.state.progress_defect_ids.clear()
        app.state.progress_defect_last_accepted = 0.0
        drive_status.latest_observation = None
        drive_status.latest_perception = None
        drive_status.latest_plan = None
        drive_status.latest_command = None
        snapshot.control_mode = drive_status.control_mode
        mission_agent.snapshot.control_mode = drive_status.control_mode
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
    if not edge_url or not edge_token:
        raise RuntimeError(
            "real-motor runtime requires both PIPECHECKKK_EDGE_URL "
            "and PIPECHECKKK_EDGE_TOKEN"
        )
    bridge = CommandBridge(HttpEdgeClient(edge_url, edge_token))
    navigation_router = NavigationRouter(base=LocalFreeSpacePlanner())
    return create_app(
        command_bridge=bridge,
        navigation_router=navigation_router,
        progress_provider=Qwen25Vl3BAwqProvider(),
        auto_drive_loop=bridge is not None,
        preload_perception=True,
        preload_progress=True,
        drive_snapshot_url=os.environ.get(
            "PIPECHECKKK_CAMERA_SNAPSHOT_URL",
            "http://192.168.100.246:8081/snapshot.jpg",
        ),
    )


app = create_runtime_app()
