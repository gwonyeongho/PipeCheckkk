from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from pipecheckkk_ai.models import (
    AgentDecision,
    AutonomyAction,
    DriveCommand,
    DriveObservation,
    LocalPlan,
    utc_now,
)


class DriveController:
    def __init__(
        self,
        *,
        base_speed: float = 0.90,
        max_speed: float = 0.90,
        turn_outer_speed: float = 0.75,
        turn_inner_speed: float = 0.05,
        bypass_speed: float = 0.45,
        kp: float = 0.30,
        ki: float = 0.0,
        kd: float = 0.08,
        ttl_ms: int = 1000,
    ) -> None:
        self.base_speed = base_speed
        self.max_speed = max_speed
        self.turn_outer_speed = turn_outer_speed
        self.turn_inner_speed = turn_inner_speed
        self.bypass_speed = bypass_speed
        self.kp = kp
        self.ki = ki
        self.kd = kd
        self.ttl_ms = ttl_ms
        self._integral = 0.0
        self._previous_error = 0.0

    def compute(self, observation: DriveObservation, *, dt_s: float) -> DriveCommand:
        if observation.frame_age_s > 3.0:
            return self._stop(observation, "Camera frame is stale; driving command was rejected.")
        if observation.perception_confidence < 0.60:
            return self._stop(
                observation,
                "Perception confidence is below the safety threshold; driving was rejected.",
            )
        self._integral += observation.center_error * dt_s
        derivative = (observation.center_error - self._previous_error) / dt_s
        self._previous_error = observation.center_error
        correction = (
            self.kp * observation.center_error
            + self.ki * self._integral
            + self.kd * derivative
        )
        left_speed = self._clamp(self.base_speed + correction)
        right_speed = self._clamp(self.base_speed - correction)
        now = utc_now()
        return DriveCommand(
            command_id=f"cmd-{uuid4().hex[:12]}",
            action="FOLLOW_PIPE",
            left_speed=left_speed,
            right_speed=right_speed,
            ttl_ms=self.ttl_ms,
            issued_at=now,
            expires_at=now + timedelta(milliseconds=self.ttl_ms),
            safety_approved=True,
            reason="관로 중심 오차를 P/PID 차동 조향으로 변환했습니다.",
            perception_model=observation.perception_model,
        )

    def compute_decision(
        self,
        observation: DriveObservation,
        decision: AgentDecision,
        *,
        dt_s: float,
    ) -> DriveCommand:
        if decision.action in {AutonomyAction.AVOID_LEFT, AutonomyAction.RECOVER_LEFT}:
            now = utc_now()
            return DriveCommand(
                command_id=f"cmd-{uuid4().hex[:12]}",
                action=decision.action.value,
                left_speed=min(self.turn_inner_speed, self.max_speed),
                right_speed=min(self.turn_outer_speed, self.max_speed),
                ttl_ms=self.ttl_ms,
                issued_at=now,
                expires_at=now + timedelta(milliseconds=self.ttl_ms),
                safety_approved=True,
                reason=decision.reason,
                perception_model=observation.perception_model,
            )
        if decision.action in {AutonomyAction.AVOID_RIGHT, AutonomyAction.RECOVER_RIGHT}:
            now = utc_now()
            return DriveCommand(
                command_id=f"cmd-{uuid4().hex[:12]}",
                action=decision.action.value,
                left_speed=min(self.turn_outer_speed, self.max_speed),
                right_speed=min(self.turn_inner_speed, self.max_speed),
                ttl_ms=self.ttl_ms,
                issued_at=now,
                expires_at=now + timedelta(milliseconds=self.ttl_ms),
                safety_approved=True,
                reason=decision.reason,
                perception_model=observation.perception_model,
            )
        if decision.action is AutonomyAction.BYPASS_OBSTACLE:
            now = utc_now()
            speed = min(self.bypass_speed, self.max_speed)
            return DriveCommand(
                command_id=f"cmd-{uuid4().hex[:12]}",
                action=decision.action.value,
                left_speed=speed,
                right_speed=speed,
                ttl_ms=self.ttl_ms,
                issued_at=now,
                expires_at=now + timedelta(milliseconds=self.ttl_ms),
                safety_approved=True,
                reason=decision.reason,
                perception_model=observation.perception_model,
            )
        if decision.action in {
            AutonomyAction.CONTINUE,
            AutonomyAction.FOLLOW_PIPE,
            AutonomyAction.REACQUIRE_CENTER,
        }:
            now = utc_now()
            return DriveCommand(
                command_id=f"cmd-{uuid4().hex[:12]}",
                action=decision.action.value,
                left_speed=self.max_speed,
                right_speed=self.max_speed,
                ttl_ms=self.ttl_ms,
                issued_at=now,
                expires_at=now + timedelta(milliseconds=self.ttl_ms),
                safety_approved=True,
                reason=decision.reason,
                perception_model=observation.perception_model,
            )
        return self._stop(observation, f"지원되지 않는 Agent 동작입니다: {decision.action.value}")

    def compute_local_plan(
        self,
        observation: DriveObservation,
        plan: LocalPlan,
        *,
        decision_model: str = "depth-local-planner",
    ) -> DriveCommand:
        if observation.frame_age_s > 3.0:
            return self._stop(
                observation,
                "Camera frame is stale; AI local plan was rejected.",
                decision_model=decision_model,
            )
        if observation.perception_confidence < 0.60:
            return self._stop(
                observation,
                "Perception confidence is too low; AI local plan was rejected.",
                decision_model=decision_model,
            )
        if plan.action == "STOP" or plan.throttle <= 0:
            return self._stop(observation, plan.reason, decision_model=decision_model)

        steering = min(1.0, max(-1.0, plan.steering))
        throttle = min(self.max_speed, max(0.0, plan.throttle))
        left_speed = self._clamp(throttle * (1.0 + steering))
        right_speed = self._clamp(throttle * (1.0 - steering))
        now = utc_now()
        command_action = (
            "BACKWARD"
            if plan.action == "AI_NAVIGATION_V3_BACKWARD"
            else "AI_LOCAL_PLAN"
        )
        return DriveCommand(
            command_id=f"cmd-{uuid4().hex[:12]}",
            action=command_action,
            left_speed=left_speed,
            right_speed=right_speed,
            ttl_ms=self.ttl_ms,
            issued_at=now,
            expires_at=now + timedelta(milliseconds=self.ttl_ms),
            safety_approved=True,
            reason=plan.reason,
            perception_model=observation.perception_model,
            decision_model=decision_model,
        )

    def _clamp(self, speed: float) -> float:
        return min(self.max_speed, max(0.0, speed))

    def _stop(
        self,
        observation: DriveObservation,
        reason: str,
        *,
        decision_model: str = "rule-policy",
    ) -> DriveCommand:
        now = utc_now()
        return DriveCommand(
            command_id=f"cmd-{uuid4().hex[:12]}",
            action="STOP",
            left_speed=0.0,
            right_speed=0.0,
            ttl_ms=self.ttl_ms,
            issued_at=now,
            expires_at=now + timedelta(milliseconds=self.ttl_ms),
            safety_approved=False,
            reason=reason,
            perception_model=observation.perception_model,
            decision_model=decision_model,
        )
