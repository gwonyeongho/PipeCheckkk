from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from threading import RLock
from typing import Protocol

from pipecheckkk_ai.models import LocalPlan, PerceptionResult


class NavigationVersion(StrEnum):
    V1 = "v1"
    V2 = "v2"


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
    v1_label: str = "V1 LocalFreeSpacePlanner"
    v2_label: str = "V2 Neural Navigation Policy"


class NavigationRouter:
    def __init__(
        self,
        *,
        v1: Planner,
        v2: Planner | None,
        initial: NavigationVersion = NavigationVersion.V1,
    ) -> None:
        if initial is NavigationVersion.V2 and v2 is None:
            raise RuntimeError("V2 navigation model is unavailable")
        self._v1 = v1
        self._v2 = v2
        self._active = initial
        self._lock = RLock()

    @property
    def active_version(self) -> NavigationVersion:
        with self._lock:
            return self._active

    @property
    def decision_model(self) -> str:
        return (
            "pipecheckkk-ai-v2-neural-policy"
            if self.active_version is NavigationVersion.V2
            else "depth-local-planner-v1"
        )

    def status(self) -> NavigationStatus:
        with self._lock:
            return NavigationStatus(
                active_version=self._active,
                v1_available=True,
                v2_available=self._v2 is not None,
            )

    def select(self, version: NavigationVersion) -> NavigationStatus:
        with self._lock:
            if version is NavigationVersion.V2 and self._v2 is None:
                raise RuntimeError("V2 navigation model is unavailable")
            self._v1.reset()
            if self._v2 is not None:
                self._v2.reset()
            self._active = version
            return self.status()

    def reset(self) -> None:
        with self._lock:
            self._v1.reset()
            if self._v2 is not None:
                self._v2.reset()

    def plan(
        self,
        perception: PerceptionResult,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        with self._lock:
            planner = self._v2 if self._active is NavigationVersion.V2 else self._v1
            assert planner is not None
            return planner.plan(
                perception,
                ultrasonic_distance_m=ultrasonic_distance_m,
            )
