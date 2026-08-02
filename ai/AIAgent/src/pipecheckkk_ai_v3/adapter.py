from __future__ import annotations

from pipecheckkk_ai.models import LocalPlan, PerceptionResult
from pipecheckkk_ai_v3.policy import (
    CameraDecisionV3,
    CameraDirectionV3,
    CameraUltrasonicPolicyV3,
)


class CameraUltrasonicPlannerV3:
    """Maps the application perception contract into the V3-owned camera contract."""

    def __init__(self, policy: CameraUltrasonicPolicyV3 | None = None) -> None:
        self._policy = policy or CameraUltrasonicPolicyV3()

    def reset(self) -> None:
        self._policy.reset()

    def plan(
        self,
        perception: PerceptionResult,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        scores: dict[CameraDirectionV3, float] = {
            "LEFT": float(perception.left_free_score),
            "FORWARD": float(perception.center_free_score),
            "RIGHT": float(perception.right_free_score),
        }
        best_score = max(scores.values())
        direction: CameraDirectionV3
        if scores["FORWARD"] >= best_score - 0.03:
            direction = "FORWARD"
        elif scores["LEFT"] >= scores["RIGHT"]:
            direction = "LEFT"
        else:
            direction = "RIGHT"
        camera = CameraDecisionV3(
            direction=direction,
            left_free_score=scores["LEFT"],
            center_free_score=scores["FORWARD"],
            right_free_score=scores["RIGHT"],
            valid=bool(perception.safe_for_control),
            obstacle_detected=perception.top_label is not None,
            confidence=float(perception.confidence),
        )
        return self._policy.plan(
            camera,
            ultrasonic_distance_m=ultrasonic_distance_m,
        )
