from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

from pipecheckkk_ai.models import LocalPlan, PerceptionResult


@dataclass(frozen=True)
class PolicyPrediction:
    steering: float
    throttle: float
    confidence: float
    left_score: float
    right_score: float
    clear_score: float


class NavigationPolicyV2:
    """Convert a learned policy prediction into a bounded local navigation plan.

    Depth/YOLO provide the observation. The injected predictor owns the learned
    left/right/clear decision. When an obstacle is present, forward/crossing is
    intentionally not part of the action space: the stronger side score wins.
    """

    def __init__(
        self,
        *,
        predictor: Callable[[list[float]], PolicyPrediction],
        model_name: str = "pipecheckkk-navigation-v2",
        obstacle_threshold: float = 0.60,
        ultrasonic_contact_threshold_m: float = 0.06,
        minimum_prediction_confidence: float = 0.60,
        minimum_avoidance_steering: float = 0.35,
        maximum_avoidance_throttle: float = 0.45,
    ) -> None:
        self.predictor = predictor
        self.model_name = model_name
        self.obstacle_threshold = obstacle_threshold
        self.ultrasonic_contact_threshold_m = ultrasonic_contact_threshold_m
        self.minimum_prediction_confidence = minimum_prediction_confidence
        self.minimum_avoidance_steering = minimum_avoidance_steering
        self.maximum_avoidance_throttle = maximum_avoidance_throttle
        self._previous_steering = 0.0

    def reset(self) -> None:
        self._previous_steering = 0.0

    def plan(
        self,
        perception: PerceptionResult,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        profile = self._profile(perception)
        if not perception.safe_for_control:
            return self._stop_plan(
                perception,
                profile,
                reason="V2 입력 perception이 제어에 안전하지 않아 주행하지 않습니다.",
            )

        ultrasonic_contact = (
            ultrasonic_distance_m is not None
            and 0.0 < ultrasonic_distance_m <= self.ultrasonic_contact_threshold_m
        )
        if ultrasonic_contact:
            return self._stop_plan(
                perception,
                profile,
                reason="V2 초음파 접촉 거리에서 장애물 통과를 막기 위해 정지합니다.",
                risk=1.0,
            )

        effective_risk = float(perception.path_blocked_probability)
        features = [
            *profile,
            effective_risk,
            float(perception.confidence),
            self._previous_steering,
        ]
        prediction = self.predictor(features)
        prediction_values = (
            prediction.steering,
            prediction.throttle,
            prediction.confidence,
            prediction.left_score,
            prediction.right_score,
            prediction.clear_score,
        )
        if not all(math.isfinite(value) for value in prediction_values):
            return self._stop_plan(
                perception,
                profile,
                reason="V2 Neural Policy 출력이 유효하지 않아 주행하지 않습니다.",
                risk=effective_risk,
                confidence=0.0,
            )
        if prediction.confidence < self.minimum_prediction_confidence:
            return self._stop_plan(
                perception,
                profile,
                reason=(
                    "V2 Neural Policy 신뢰도가 기준보다 낮아 주행하지 않습니다. "
                    f"예측 신뢰도 {prediction.confidence:.2f}."
                ),
                risk=effective_risk,
                confidence=prediction.confidence,
            )
        steering = self._clamp(prediction.steering, -1.0, 1.0)
        throttle = self._clamp(prediction.throttle, 0.0, 0.90)
        obstacle = effective_risk >= self.obstacle_threshold

        if obstacle:
            if prediction.right_score >= prediction.left_score:
                steering = max(self.minimum_avoidance_steering, abs(steering))
                action = "AI_NAVIGATION_V2_AVOID_RIGHT"
                direction = "우측 회피"
            else:
                steering = -max(self.minimum_avoidance_steering, abs(steering))
                action = "AI_NAVIGATION_V2_AVOID_LEFT"
                direction = "좌측 회피"
            throttle = min(throttle, self.maximum_avoidance_throttle)
        else:
            action = "AI_NAVIGATION_V2_FOLLOW"
            direction = "경로 추종"

        selected_sector = min(8, max(0, round((steering + 1.0) * 4.0)))
        self._previous_steering = steering
        return LocalPlan(
            action=action,
            steering=steering,
            throttle=throttle,
            risk=effective_risk,
            confidence=self._clamp(prediction.confidence, 0.0, 1.0),
            selected_sector=selected_sector,
            candidate_scores=profile,
            smoothed_free_space=profile,
            reason=(
                f"V2 Neural Policy가 {direction}를 선택했습니다. "
                f"좌측 점수 {prediction.left_score:.2f}, "
                f"우측 점수 {prediction.right_score:.2f}, "
                f"장애물 위험 {effective_risk:.2f}."
            ),
        )

    def _stop_plan(
        self,
        perception: PerceptionResult,
        profile: list[float],
        *,
        reason: str,
        risk: float | None = None,
        confidence: float | None = None,
    ) -> LocalPlan:
        self._previous_steering = 0.0
        return LocalPlan(
            action="STOP",
            steering=0.0,
            throttle=0.0,
            risk=float(perception.path_blocked_probability) if risk is None else risk,
            confidence=float(perception.confidence) if confidence is None else confidence,
            selected_sector=4,
            candidate_scores=profile,
            smoothed_free_space=profile,
            reason=reason,
        )

    @staticmethod
    def _profile(perception: PerceptionResult) -> list[float]:
        profile = list(perception.free_space_profile)
        if len(profile) != 9:
            raise ValueError("V2 navigation requires a 9-sector free-space profile")
        return [NavigationPolicyV2._clamp(float(value), 0.0, 1.0) for value in profile]

    @staticmethod
    def _clamp(value: float, lower: float, upper: float) -> float:
        return min(upper, max(lower, value))
