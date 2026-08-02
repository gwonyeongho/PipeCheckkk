from __future__ import annotations

from pipecheckkk_ai.models import LocalPlan, PerceptionResult
from pipecheckkk_ai_v4.policy import (
    DetourPhaseV4,
    ReferenceDetourPolicyV4,
    ScanResultV4,
)


class ReferenceDetourPlannerV4:
    """Turns the application perception contract into one camera sweep.

    The reference implementations sweep a servo-mounted ultrasonic sensor before
    committing to a side; this adapter hands the policy the equivalent sweep
    taken from the camera free-space histogram.
    """

    def __init__(
        self,
        policy: ReferenceDetourPolicyV4 | None = None,
        *,
        blocked_probability_threshold: float = 0.60,
    ) -> None:
        self._policy = policy or ReferenceDetourPolicyV4()
        self._blocked_probability_threshold = blocked_probability_threshold

    @property
    def phase(self) -> DetourPhaseV4:
        return self._policy.phase

    def reset(self) -> None:
        self._policy.reset()

    def plan(
        self,
        perception: PerceptionResult,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        profile = tuple(float(value) for value in perception.free_space_profile)
        scan = ScanResultV4(
            left_free_score=float(perception.left_free_score),
            center_free_score=float(perception.center_free_score),
            right_free_score=float(perception.right_free_score),
            valid=bool(perception.safe_for_control),
            obstacle_ahead=(
                perception.top_label is not None
                or float(perception.path_blocked_probability) >= self._blocked_probability_threshold
            ),
            confidence=float(perception.confidence),
            histogram=profile if len(profile) == 9 else (),
        )
        return self._policy.plan(scan, ultrasonic_distance_m=ultrasonic_distance_m)
