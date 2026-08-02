from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from threading import RLock
from time import monotonic
from typing import Callable, Protocol

from pipecheckkk_ai.models import LocalPlan, PerceptionResult


V1_V3_CLEARANCE_SPEED_MPS = 0.10
V1_V3_CLEARANCE_THROTTLE = 0.40


class NavigationVersion(StrEnum):
    V1 = "v1"
    V2 = "v2"
    V3 = "v3"
    V4 = "v4"


class Planner(Protocol):
    def reset(self) -> None: ...

    def plan(
        self,
        perception: PerceptionResult,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan: ...


@dataclass(frozen=True)
class NavigationStatus:
    active_version: NavigationVersion
    v1_available: bool
    v2_available: bool
    v3_available: bool
    v4_available: bool = False
    v1_label: str = "V1 LocalFreeSpacePlanner"
    v2_label: str = "V2 Neural Navigation Policy"
    v3_label: str = "V3 Camera + Ultrasonic Reference Policy"
    v4_label: str = "V4 Reference Detour + Path Rejoin Policy"


class NavigationRouter:
    def __init__(
        self,
        *,
        v1: Planner,
        v2: Planner | None,
        v3: Planner | None = None,
        v4: Planner | None = None,
        initial: NavigationVersion = NavigationVersion.V1,
        monotonic_clock: Callable[[], float] = monotonic,
        robot_length_m: float = 0.20,
        body_clearance_margin_m: float = 0.10,
        minimum_avoidance_s: float = 0.20,
        recovery_throttle: float = 0.45,
    ) -> None:
        if initial is NavigationVersion.V2 and v2 is None:
            raise RuntimeError("V2 navigation model is unavailable")
        if initial is NavigationVersion.V3 and v3 is None:
            raise RuntimeError("V3 navigation policy is unavailable")
        if initial is NavigationVersion.V4 and v4 is None:
            raise RuntimeError("V4 navigation policy is unavailable")
        if robot_length_m <= 0:
            raise ValueError("robot body clearance settings must be positive")
        if body_clearance_margin_m < 0:
            raise ValueError("V1/V3 clearance distance settings are invalid")
        if minimum_avoidance_s <= 0:
            raise ValueError("avoidance timing settings are invalid")
        if not 0 < recovery_throttle <= 0.45:
            raise ValueError("recovery throttle must be in (0, 0.45]")
        self._v1 = v1
        self._v2 = v2
        self._v3 = v3
        self._v4 = v4
        self._active = initial
        self._lock = RLock()
        self._monotonic = monotonic_clock
        self._robot_length_m = robot_length_m
        # V1/V3 use the front-sensor geometry: 20 cm body + safety margin.
        self._body_clearance_margin_m = body_clearance_margin_m
        self._minimum_avoidance_s = minimum_avoidance_s
        self._recovery_throttle = recovery_throttle
        self._avoidance_direction = 0
        self._avoidance_steering = 0.0
        self._avoidance_started_at: float | None = None
        self._avoidance_turn_duration_s = 0.0
        self._clearance_until: float | None = None
        self._recovery_until: float | None = None
        self._terminal_stop_plan: LocalPlan | None = None

    @property
    def active_version(self) -> NavigationVersion:
        with self._lock:
            return self._active

    @property
    def decision_model(self) -> str:
        if self.active_version is NavigationVersion.V2:
            return "pipecheckkk-ai-v2-neural-policy"
        if self.active_version is NavigationVersion.V3:
            return "camera-ultrasonic-reference-v3"
        if self.active_version is NavigationVersion.V4:
            return "reference-detour-rejoin-v4"
        return "depth-local-planner-v1"

    def status(self) -> NavigationStatus:
        with self._lock:
            return NavigationStatus(
                active_version=self._active,
                v1_available=True,
                v2_available=self._v2 is not None,
                v3_available=self._v3 is not None,
                v4_available=self._v4 is not None,
            )

    def select(self, version: NavigationVersion) -> NavigationStatus:
        with self._lock:
            if version is NavigationVersion.V2 and self._v2 is None:
                raise RuntimeError("V2 navigation model is unavailable")
            if version is NavigationVersion.V3 and self._v3 is None:
                raise RuntimeError("V3 navigation policy is unavailable")
            if version is NavigationVersion.V4 and self._v4 is None:
                raise RuntimeError("V4 navigation policy is unavailable")
            self._v1.reset()
            if self._v2 is not None:
                self._v2.reset()
            if self._v3 is not None:
                self._v3.reset()
            if self._v4 is not None:
                self._v4.reset()
            self._reset_recovery()
            self._active = version
            return self.status()

    def reset(self) -> None:
        with self._lock:
            self._v1.reset()
            if self._v2 is not None:
                self._v2.reset()
            if self._v3 is not None:
                self._v3.reset()
            if self._v4 is not None:
                self._v4.reset()
            self._reset_recovery()

    def _reset_recovery(self) -> None:
        self._avoidance_direction = 0
        self._avoidance_steering = 0.0
        self._avoidance_started_at = None
        self._avoidance_turn_duration_s = 0.0
        self._clearance_until = None
        self._recovery_until = None
        self._terminal_stop_plan = None

    @staticmethod
    def _avoidance_direction_for(plan: LocalPlan) -> int:
        if plan.action.endswith("AVOID_LEFT"):
            return -1
        if plan.action.endswith("AVOID_RIGHT"):
            return 1
        if "강제 회피" in plan.reason and abs(plan.steering) >= 0.35:
            return -1 if plan.steering < 0 else 1
        return 0

    def _body_clearance_plan(self, plan: LocalPlan) -> LocalPlan:
        distance_m, duration_s = self._clearance_profile()
        return plan.model_copy(
            deep=True,
            update={
                "action": "AI_PATH_BODY_CLEARANCE",
                "steering": 0.0,
                "throttle": V1_V3_CLEARANCE_THROTTLE,
                "selected_sector": 4,
                "reason": (
                    f"로봇 뒤쪽까지 장애물을 벗어나도록 {distance_m:.2f}m를 "
                    f"throttle {V1_V3_CLEARANCE_THROTTLE:.2f}에서 보정된 "
                    f"{V1_V3_CLEARANCE_SPEED_MPS:.2f}m/s 명령으로 "
                    f"{duration_s:.2f}초 직진합니다."
                ),
            },
        )

    def _clearance_profile(self) -> tuple[float, float]:
        distance_m = self._robot_length_m + self._body_clearance_margin_m
        return distance_m, distance_m / V1_V3_CLEARANCE_SPEED_MPS

    @staticmethod
    def _recovery_complete_stop(plan: LocalPlan) -> LocalPlan:
        return plan.model_copy(
            deep=True,
            update={
                "action": "STOP",
                "steering": 0.0,
                "throttle": 0.0,
                "risk": 0.0,
                "selected_sector": 4,
                "reason": "장애물 회피와 원래 경로 복귀 완료 후 모터를 정지합니다.",
            },
        )

    def _recovery_plan(self, plan: LocalPlan) -> LocalPlan:
        recover_left = self._avoidance_direction > 0
        direction = "LEFT" if recover_left else "RIGHT"
        steering = -self._avoidance_direction * self._avoidance_steering
        return plan.model_copy(
            deep=True,
            update={
                "action": f"AI_PATH_RECOVER_{direction}",
                "steering": steering,
                "throttle": min(plan.throttle, self._recovery_throttle),
                "selected_sector": 1 if recover_left else 7,
                "reason": "차체가 장애물을 통과해 원래 진행 방향으로 복귀하도록 반대 조향합니다.",
            },
        )

    def plan(
        self,
        perception: PerceptionResult,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        with self._lock:
            if self._active is NavigationVersion.V2:
                assert self._v2 is not None
                return self._v2.plan(
                    perception,
                    ultrasonic_distance_m=ultrasonic_distance_m,
                )
            if self._terminal_stop_plan is not None:
                return self._terminal_stop_plan.model_copy(deep=True)
            if self._active is NavigationVersion.V3:
                planner = self._v3
            elif self._active is NavigationVersion.V4:
                planner = self._v4
            else:
                planner = self._v1
            assert planner is not None
            base_plan = planner.plan(
                perception,
                ultrasonic_distance_m=ultrasonic_distance_m,
            )
            if self._active is NavigationVersion.V4:
                self._reset_recovery()
                return base_plan
            if (
                base_plan.action == "STOP"
                or base_plan.throttle <= 0.0
                or not perception.safe_for_control
            ):
                self._reset_recovery()
                return base_plan

            now = self._monotonic()
            avoidance_direction = self._avoidance_direction_for(base_plan)
            if avoidance_direction:
                if (
                    self._avoidance_started_at is None
                    or self._clearance_until is not None
                    or self._recovery_until is not None
                    or avoidance_direction != self._avoidance_direction
                ):
                    self._avoidance_started_at = now
                self._avoidance_direction = avoidance_direction
                self._avoidance_steering = max(
                    self._avoidance_steering,
                    abs(base_plan.steering),
                )
                self._clearance_until = None
                self._recovery_until = None
                return base_plan

            if self._avoidance_started_at is None:
                return base_plan

            if self._clearance_until is None and self._recovery_until is None:
                elapsed = max(0.0, now - self._avoidance_started_at)
                if elapsed < self._minimum_avoidance_s:
                    direction = "LEFT" if self._avoidance_direction < 0 else "RIGHT"
                    return base_plan.model_copy(
                        deep=True,
                        update={
                            "action": f"AI_PATH_AVOID_{direction}",
                            "steering": self._avoidance_direction * self._avoidance_steering,
                            "throttle": min(base_plan.throttle, self._recovery_throttle),
                            "reason": "장애물이 사라져도 최소 회피 조향 시간을 유지합니다.",
                        },
                    )
                self._avoidance_turn_duration_s = max(self._minimum_avoidance_s, elapsed)
                _, clearance_duration_s = self._clearance_profile()
                self._clearance_until = now + clearance_duration_s
                return self._body_clearance_plan(base_plan)

            if self._clearance_until is not None:
                if now < self._clearance_until:
                    return self._body_clearance_plan(base_plan)
                self._clearance_until = None
                self._recovery_until = now + self._avoidance_turn_duration_s
                return self._recovery_plan(base_plan)

            assert self._recovery_until is not None
            if now < self._recovery_until:
                return self._recovery_plan(base_plan)

            if self._active in {NavigationVersion.V1, NavigationVersion.V3}:
                stopped = self._recovery_complete_stop(base_plan)
                self._reset_recovery()
                self._terminal_stop_plan = stopped
                return stopped

            self._reset_recovery()
            return base_plan
