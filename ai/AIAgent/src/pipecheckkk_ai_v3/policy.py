from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from time import monotonic
from typing import Callable, Literal

from pipecheckkk_ai.models import LocalPlan

CameraDirectionV3 = Literal["LEFT", "FORWARD", "RIGHT"]


@dataclass(frozen=True, slots=True)
class CameraDecisionV3:
    """V3-owned camera output; no V1/V2 risk or planner fields."""

    direction: CameraDirectionV3
    left_free_score: float
    center_free_score: float
    right_free_score: float
    valid: bool
    obstacle_detected: bool = False
    confidence: float = 1.0


class CameraUltrasonicPolicyV3:
    """External-reference camera steering with front-ultrasonic arbitration."""

    contact_distance_m = 0.02
    safe_distance_m = 0.30
    current_distance_weight = 0.80
    reverse_duration_s = 2.0
    reverse_throttle = 0.20

    def __init__(self, *, monotonic_clock: Callable[[], float] = monotonic) -> None:
        self._monotonic = monotonic_clock
        self._filtered_distance_m: float | None = None
        self._avoiding_obstacle = False
        self._avoidance_direction: Literal["LEFT", "RIGHT"] | None = None
        self._contact_stop_pending = False
        self._reverse_until: float | None = None
        self._contact_recovery_complete = False

    def reset(self) -> None:
        self._filtered_distance_m = None
        self._avoiding_obstacle = False
        self._avoidance_direction = None
        self._contact_stop_pending = False
        self._reverse_until = None
        self._contact_recovery_complete = False

    def plan(
        self,
        camera: CameraDecisionV3,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        profile = self._profile(camera)
        if not camera.valid:
            return self._stop(
                camera,
                profile,
                reason="V3 카메라 결과가 유효하지 않아 정지합니다.",
            )
        if self._reverse_until is not None:
            if self._monotonic() < self._reverse_until:
                return self._backward(camera, profile)
            self._reverse_until = None
            self._contact_recovery_complete = True
            return self._stop(
                camera,
                profile,
                reason="V3 접촉 회피를 위한 저속 2초 후진을 마쳐 정지합니다.",
            )
        if self._contact_stop_pending:
            self._contact_stop_pending = False
            self._reverse_until = self._monotonic() + self.reverse_duration_s
            return self._backward(camera, profile)
        if ultrasonic_distance_m is None:
            if self._avoiding_obstacle and not camera.obstacle_detected:
                return self._return_forward(camera, profile)
            return self._stop(
                camera,
                profile,
                reason="V3 전면 초음파 측정값이 없어 정지합니다.",
            )
        raw_distance_m = float(ultrasonic_distance_m)
        if not isfinite(raw_distance_m) or raw_distance_m < 0.0:
            return self._stop(
                camera,
                profile,
                reason="V3 초음파 값이 비정상이라 안전하게 정지합니다.",
            )
        if raw_distance_m <= self.contact_distance_m:
            if not self._contact_recovery_complete:
                self._contact_stop_pending = True
            return self._stop(
                camera,
                profile,
                reason=(
                    f"V3 최전면 초음파가 {raw_distance_m * 100:.1f}cm 접촉 구간을 "
                    "감지해 먼저 정지합니다."
                ),
            )
        self._contact_recovery_complete = False

        # The sensor is on the front face: raw range already equals front clearance.
        # Only the <=2 cm contact sequence stops; every distance above it may avoid.
        filtered_distance_m = self._filter_distance(raw_distance_m)
        if filtered_distance_m < self.safe_distance_m:
            return self._warning_turn(camera, profile, filtered_distance_m)
        if self._avoiding_obstacle and not camera.obstacle_detected:
            return self._return_forward(camera, profile)
        return self._camera_steering(camera, profile)

    def _warning_turn(
        self,
        camera: CameraDecisionV3,
        profile: list[float],
        distance_m: float,
    ) -> LocalPlan:
        self._avoiding_obstacle = True
        if self._avoidance_direction is None:
            self._avoidance_direction = (
                "LEFT" if camera.left_free_score >= camera.right_free_score else "RIGHT"
            )
        direction = self._avoidance_direction
        turn_left = direction == "LEFT"
        distance_risk = (self.safe_distance_m - distance_m) / (
            self.safe_distance_m - self.contact_distance_m
        )
        return LocalPlan(
            action=f"AI_NAVIGATION_V3_AVOID_{direction}",
            steering=-0.85 if turn_left else 0.85,
            throttle=0.30,
            risk=min(1.0, max(0.0, distance_risk)),
            confidence=self._confidence(camera),
            selected_sector=1 if turn_left else 7,
            candidate_scores=profile,
            smoothed_free_space=profile,
            reason=(
                f"V3 초음파 {distance_m * 100:.1f}cm 경계 구간에서 "
                f"카메라가 더 넓게 본 {'왼쪽' if turn_left else '오른쪽'}으로 회피합니다."
            ),
        )

    def _camera_steering(
        self,
        camera: CameraDecisionV3,
        profile: list[float],
    ) -> LocalPlan:
        steering = {"LEFT": -0.45, "FORWARD": 0.0, "RIGHT": 0.45}
        sector = {"LEFT": 1, "FORWARD": 4, "RIGHT": 7}
        korean = {"LEFT": "왼쪽", "FORWARD": "중앙", "RIGHT": "오른쪽"}
        best_score = {
            "LEFT": camera.left_free_score,
            "FORWARD": camera.center_free_score,
            "RIGHT": camera.right_free_score,
        }[camera.direction]
        return LocalPlan(
            action=f"AI_NAVIGATION_V3_CAMERA_{camera.direction}",
            steering=steering[camera.direction],
            throttle=0.40 if camera.direction == "FORWARD" else 0.35,
            risk=min(1.0, max(0.0, 1.0 - float(best_score))),
            confidence=self._confidence(camera),
            selected_sector=sector[camera.direction],
            candidate_scores=profile,
            smoothed_free_space=profile,
            reason=(
                f"V3 카메라가 {korean[camera.direction]} 경로를 가장 넓게 보아 "
                "해당 방향으로 주행합니다."
            ),
        )

    def _return_forward(
        self,
        camera: CameraDecisionV3,
        profile: list[float],
    ) -> LocalPlan:
        self._avoiding_obstacle = False
        self._avoidance_direction = None
        self._filtered_distance_m = None
        return LocalPlan(
            action="AI_NAVIGATION_V3_RETURN_FORWARD",
            steering=0.0,
            throttle=0.40,
            risk=0.0,
            confidence=self._confidence(camera),
            selected_sector=4,
            candidate_scores=profile,
            smoothed_free_space=profile,
            reason=(
                "V3 카메라에서 회피 대상이 사라지고 전방 30cm 이상이 확보되어 "
                "원래 직선 경로로 복귀합니다."
            ),
        )

    def _backward(
        self,
        camera: CameraDecisionV3,
        profile: list[float],
    ) -> LocalPlan:
        return LocalPlan(
            action="AI_NAVIGATION_V3_BACKWARD",
            steering=0.0,
            throttle=self.reverse_throttle,
            risk=1.0,
            confidence=self._confidence(camera),
            selected_sector=4,
            candidate_scores=profile,
            smoothed_free_space=profile,
            reason="V3 접촉 회피를 위해 양쪽 모터를 저속으로 2초 후진합니다.",
        )

    def _stop(
        self,
        camera: CameraDecisionV3,
        profile: list[float],
        *,
        reason: str,
    ) -> LocalPlan:
        return LocalPlan(
            action="STOP",
            steering=0.0,
            throttle=0.0,
            risk=1.0,
            confidence=self._confidence(camera),
            selected_sector=4,
            candidate_scores=profile,
            smoothed_free_space=profile,
            reason=reason,
        )

    def _filter_distance(self, current: float) -> float:
        if self._filtered_distance_m is None:
            self._filtered_distance_m = current
        else:
            self._filtered_distance_m = (
                self.current_distance_weight * current
                + (1.0 - self.current_distance_weight) * self._filtered_distance_m
            )
        return self._filtered_distance_m

    @staticmethod
    def _confidence(camera: CameraDecisionV3) -> float:
        return min(1.0, max(0.0, float(camera.confidence)))

    @staticmethod
    def _profile(camera: CameraDecisionV3) -> list[float]:
        values = (
            camera.left_free_score,
            camera.center_free_score,
            camera.right_free_score,
        )
        left, center, right = [min(1.0, max(0.0, float(value))) for value in values]
        return [left] * 3 + [center] * 3 + [right] * 3
