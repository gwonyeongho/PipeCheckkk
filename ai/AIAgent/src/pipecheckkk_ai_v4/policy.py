"""Reference-derived detour navigation policy V4.

The maneuver is ported from published obstacle-avoidance implementations, not
from this project's own V1-V3 planners:

* Rectangular detour built from turn / forward legs, followed by reacquisition
  of the reference path - the Arduino line-follower + HC-SR04 family, e.g.
  Jeydori/Line-Follower-with-and-without-Obstacle-Avoidance-on-Specific-Track-
  (turn right 400ms, forward 275ms, turn left 250ms, forward 400ms, then trust
  the line sensor) and PruthuviDe/Arduino-Line-Following-Obstacle-Avoiding-Robot
  ("avoid obstacles ... and then come back to the original path").
* Scanning both sides before committing to one - the servo-mounted ultrasonic
  sweep of those repositories, replaced here by the camera free-space histogram.
* Closing the detour with measured travel instead of hard-coded delays -
  "Obstacle Avoidance Based on Ultrasonic Sensors and Optical Encoders", where
  wheel encoders measure how far the robot went sideways. This robot has no
  encoders, so the commanded velocity is integrated instead (virtual encoder).
* Undoing exactly what the detour introduced - Bug1's leave point, expressed as
  the accumulated heading and lateral offset that must be driven back to zero.
* Choosing the widest opening from a histogram - VFH (Borenstein & Koren).
* Never steering back toward the reference path while the obstacle is still in
  front - the failure mode documented in the Nav2 / 3Laws Supervisor tutorial.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import cos, degrees, isfinite, sin
from time import monotonic
from typing import Callable

from pipecheckkk_ai.models import LocalPlan


class DetourPhaseV4(StrEnum):
    """Legs of the reference rectangular detour."""

    CRUISE = "CRUISE"
    TURN_OUT = "TURN_OUT"
    PASS = "PASS"
    TURN_IN = "TURN_IN"
    CLOSE = "CLOSE"
    STRAIGHTEN = "STRAIGHTEN"
    REJOIN = "REJOIN"


@dataclass(frozen=True, slots=True)
class ScanResultV4:
    """One camera sweep, the stand-in for the servo-mounted ultrasonic scan."""

    left_free_score: float
    center_free_score: float
    right_free_score: float
    valid: bool
    obstacle_ahead: bool = False
    confidence: float = 1.0
    histogram: tuple[float, ...] = ()


@dataclass(frozen=True, slots=True)
class DeadReckoningV4:
    """Virtual encoder state: what the detour has added so far."""

    heading_rad: float = 0.0
    lateral_m: float = 0.0
    forward_m: float = 0.0
    elapsed_s: float = 0.0

    def advance(
        self,
        *,
        steering: float,
        throttle: float,
        dt_s: float,
        turn_rate_rad_s: float,
        speed_mps: float,
    ) -> DeadReckoningV4:
        heading = self.heading_rad + steering * turn_rate_rad_s * dt_s
        speed = throttle * speed_mps
        return DeadReckoningV4(
            heading_rad=heading,
            lateral_m=self.lateral_m + speed * sin(heading) * dt_s,
            forward_m=self.forward_m + speed * cos(heading) * dt_s,
            elapsed_s=self.elapsed_s + dt_s,
        )


class ReferenceDetourPolicyV4:
    """Scan, commit to a side, drive a rectangular detour, then undo it."""

    # Detection thresholds, with hysteresis so a marginal reading cannot flap
    # the maneuver on and off (the line-follower references use a single 15cm
    # trigger; hysteresis is the VFH-side correction to that).
    contact_distance_m = 0.02
    trigger_distance_m = 0.30
    clear_distance_m = 0.45

    # Detour geometry. lateral_clearance_m is the sideways travel the encoder
    # reference measures before it considers the obstacle passed.
    turn_out_heading_rad = 0.61
    lateral_clearance_m = 0.25
    heading_tolerance_rad = 0.05
    max_leg_s = 6.0
    max_detour_heading_rad = 1.75

    # Path reacquisition: the references wait for the IR sensor to see the line
    # again; with no line, N consecutive wide-open center frames stand in.
    rejoin_center_score = 0.55
    rejoin_frames_required = 3

    # Commanded-motion model for the virtual encoder.
    max_speed_mps = 0.35
    max_turn_rate_rad_s = 1.20
    max_step_s = 0.50

    turn_steering = 0.85
    turn_throttle = 0.30
    pass_throttle = 0.35
    cruise_throttle = 0.40

    def __init__(self, *, monotonic_clock: Callable[[], float] = monotonic) -> None:
        self._monotonic = monotonic_clock
        self._phase = DetourPhaseV4.CRUISE
        self._detour_sign = 0
        self._odometry = DeadReckoningV4()
        self._rejoin_frames = 0
        self._last_step_at: float | None = None

    @property
    def phase(self) -> DetourPhaseV4:
        return self._phase

    @property
    def odometry(self) -> DeadReckoningV4:
        return self._odometry

    def reset(self) -> None:
        self._phase = DetourPhaseV4.CRUISE
        self._detour_sign = 0
        self._odometry = DeadReckoningV4()
        self._rejoin_frames = 0
        self._last_step_at = None

    def plan(
        self,
        scan: ScanResultV4,
        *,
        ultrasonic_distance_m: float | None,
    ) -> LocalPlan:
        dt_s = self._step_seconds()
        histogram = self._histogram(scan)

        if not scan.valid:
            return self._stop(
                scan,
                histogram,
                reason="V4 카메라 스캔이 유효하지 않아 정지합니다.",
            )
        if ultrasonic_distance_m is None:
            return self._stop(
                scan,
                histogram,
                reason="V4 전면 초음파 측정값이 없어 정지합니다.",
            )
        distance_m = float(ultrasonic_distance_m)
        if not isfinite(distance_m) or distance_m < 0.0:
            return self._stop(
                scan,
                histogram,
                reason="V4 초음파 값이 비정상이라 정지합니다.",
            )
        if distance_m <= self.contact_distance_m:
            return self._stop(
                scan,
                histogram,
                reason=(
                    f"V4 초음파 {distance_m * 100:.1f}cm 접촉 구간이라 우회를 중단하고 정지합니다."
                ),
            )

        blocked = distance_m < self.trigger_distance_m
        if self._phase is DetourPhaseV4.CRUISE:
            if not blocked:
                return self._cruise(scan, histogram, distance_m)
            return self._begin_detour(scan, histogram, distance_m)

        # The reference-path side of the maneuver must never be entered while
        # the obstacle is still in front; widen the detour instead.
        if blocked and self._phase is not DetourPhaseV4.TURN_OUT:
            return self._widen_detour(scan, histogram, distance_m)

        if self._phase is DetourPhaseV4.TURN_OUT:
            return self._turn_out(scan, histogram, distance_m, dt_s)
        if self._phase is DetourPhaseV4.PASS:
            return self._pass(scan, histogram, distance_m, dt_s)
        if self._phase is DetourPhaseV4.TURN_IN:
            return self._turn_in(scan, histogram, distance_m, dt_s)
        if self._phase is DetourPhaseV4.CLOSE:
            return self._close(scan, histogram, distance_m, dt_s)
        if self._phase is DetourPhaseV4.STRAIGHTEN:
            return self._straighten(scan, histogram, distance_m, dt_s)
        return self._rejoin(scan, histogram, distance_m, dt_s)

    def _begin_detour(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
    ) -> LocalPlan:
        self._detour_sign = self._scan_for_side(histogram)
        self._odometry = DeadReckoningV4()
        self._rejoin_frames = 0
        self._phase = DetourPhaseV4.TURN_OUT
        side = "왼쪽" if self._detour_sign < 0 else "오른쪽"
        return self._turn_plan(
            scan,
            histogram,
            distance_m,
            steering=self._detour_sign * self.turn_steering,
            action="AI_NAVIGATION_V4_DETOUR_TURN_" + ("LEFT" if self._detour_sign < 0 else "RIGHT"),
            reason=(
                f"V4 초음파 {distance_m * 100:.1f}cm 장애물을 만나 좌우를 스캔했고 "
                f"더 넓게 열린 {side}으로 우회를 시작합니다."
            ),
        )

    def _widen_detour(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
    ) -> LocalPlan:
        self._enter_phase(DetourPhaseV4.TURN_OUT)
        self._rejoin_frames = 0
        side = "왼쪽" if self._detour_sign < 0 else "오른쪽"
        return self._turn_plan(
            scan,
            histogram,
            distance_m,
            steering=self._detour_sign * self.turn_steering,
            action="AI_NAVIGATION_V4_DETOUR_TURN_" + ("LEFT" if self._detour_sign < 0 else "RIGHT"),
            reason=(
                f"V4 복귀 도중 초음파 {distance_m * 100:.1f}cm 장애물을 다시 만나 "
                f"복귀를 미루고 {side} 우회를 넓힙니다."
            ),
        )

    def _turn_out(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
        dt_s: float,
    ) -> LocalPlan:
        steering = self._detour_sign * self.turn_steering
        self._integrate(steering=steering, throttle=self.turn_throttle, dt_s=dt_s)
        turned = self._odometry.heading_rad * self._detour_sign
        if turned >= self.max_detour_heading_rad:
            return self._stop(
                scan,
                histogram,
                reason=(
                    f"V4가 {degrees(turned):.0f}도까지 우회했는데도 전방 "
                    f"{distance_m * 100:.1f}cm가 계속 막혀 우회로가 없다고 판단해 "
                    "정지합니다."
                ),
            )
        if turned >= self.turn_out_heading_rad:
            self._enter_phase(DetourPhaseV4.PASS)
        return self._turn_plan(
            scan,
            histogram,
            distance_m,
            steering=steering,
            action="AI_NAVIGATION_V4_DETOUR_TURN_" + ("LEFT" if self._detour_sign < 0 else "RIGHT"),
            reason=(
                f"V4 우회 진입 회전 중입니다. 누적 조향각 {degrees(abs(turned)):.0f}도 / "
                f"목표 {degrees(self.turn_out_heading_rad):.0f}도."
            ),
        )

    def _pass(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
        dt_s: float,
    ) -> LocalPlan:
        self._integrate(steering=0.0, throttle=self.pass_throttle, dt_s=dt_s)
        lateral = self._odometry.lateral_m * self._detour_sign
        passed = (
            lateral >= self.lateral_clearance_m
            and distance_m >= self.clear_distance_m
            and not scan.obstacle_ahead
        )
        if passed or self._odometry.elapsed_s >= self.max_leg_s:
            self._enter_phase(DetourPhaseV4.TURN_IN)
        return LocalPlan(
            action="AI_NAVIGATION_V4_DETOUR_PASS",
            steering=0.0,
            throttle=self.pass_throttle,
            risk=self._risk(distance_m),
            confidence=self._confidence(scan),
            selected_sector=4,
            candidate_scores=list(histogram),
            smoothed_free_space=list(histogram),
            reason=(
                f"V4 장애물 옆을 통과 중입니다. 가상 엔코더 측방 이동 {lateral * 100:.1f}cm / "
                f"목표 {self.lateral_clearance_m * 100:.0f}cm."
            ),
        )

    def _turn_in(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
        dt_s: float,
    ) -> LocalPlan:
        steering = -self._detour_sign * self.turn_steering
        self._integrate(steering=steering, throttle=self.turn_throttle, dt_s=dt_s)
        heading = self._odometry.heading_rad * self._detour_sign
        if heading <= -self.turn_out_heading_rad:
            self._enter_phase(DetourPhaseV4.CLOSE)
        return self._turn_plan(
            scan,
            histogram,
            distance_m,
            steering=steering,
            action="AI_NAVIGATION_V4_RETURN_TURN_" + ("RIGHT" if self._detour_sign < 0 else "LEFT"),
            reason=(
                "V4 원래 경로 쪽으로 되돌아가는 회전 중입니다. "
                f"현재 조향각 {degrees(heading):.0f}도 / 목표 "
                f"{-degrees(self.turn_out_heading_rad):.0f}도."
            ),
        )

    def _close(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
        dt_s: float,
    ) -> LocalPlan:
        self._integrate(steering=0.0, throttle=self.pass_throttle, dt_s=dt_s)
        lateral = self._odometry.lateral_m * self._detour_sign
        if lateral <= 0.0 or self._odometry.elapsed_s >= self.max_leg_s:
            self._enter_phase(DetourPhaseV4.STRAIGHTEN)
        return LocalPlan(
            action="AI_NAVIGATION_V4_RETURN_CLOSE",
            steering=0.0,
            throttle=self.pass_throttle,
            risk=self._risk(distance_m),
            confidence=self._confidence(scan),
            selected_sector=4,
            candidate_scores=list(histogram),
            smoothed_free_space=list(histogram),
            reason=(
                "V4 우회로 벌어진 측방 거리를 되감는 중입니다. "
                f"남은 이탈 {max(0.0, lateral) * 100:.1f}cm."
            ),
        )

    def _straighten(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
        dt_s: float,
    ) -> LocalPlan:
        steering = self._detour_sign * self.turn_steering
        self._integrate(steering=steering, throttle=self.turn_throttle, dt_s=dt_s)
        heading = self._odometry.heading_rad
        if abs(heading) <= self.heading_tolerance_rad:
            self._enter_phase(DetourPhaseV4.REJOIN)
            self._rejoin_frames = 0
        return self._turn_plan(
            scan,
            histogram,
            distance_m,
            steering=steering,
            action="AI_NAVIGATION_V4_RETURN_STRAIGHTEN",
            reason=(
                "V4 원래 진행 방향으로 기수를 맞추는 중입니다. "
                f"남은 조향각 {degrees(abs(heading)):.0f}도."
            ),
        )

    def _rejoin(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
        dt_s: float,
    ) -> LocalPlan:
        self._integrate(steering=0.0, throttle=self.cruise_throttle, dt_s=dt_s)
        reacquired = (
            scan.center_free_score >= self.rejoin_center_score
            and not scan.obstacle_ahead
            and distance_m >= self.clear_distance_m
        )
        self._rejoin_frames = self._rejoin_frames + 1 if reacquired else 0
        if self._rejoin_frames >= self.rejoin_frames_required:
            self._phase = DetourPhaseV4.CRUISE
            self._detour_sign = 0
            self._odometry = DeadReckoningV4()
            self._rejoin_frames = 0
            return LocalPlan(
                action="AI_NAVIGATION_V4_PATH_REJOINED",
                steering=0.0,
                throttle=self.cruise_throttle,
                risk=self._risk(distance_m),
                confidence=self._confidence(scan),
                selected_sector=4,
                candidate_scores=list(histogram),
                smoothed_free_space=list(histogram),
                reason=(
                    f"V4 카메라가 {self.rejoin_frames_required}프레임 연속으로 원래 경로를 "
                    "다시 확인해 우회를 종료합니다."
                ),
            )
        return LocalPlan(
            action="AI_NAVIGATION_V4_REJOIN_FORWARD",
            steering=0.0,
            throttle=self.cruise_throttle,
            risk=self._risk(distance_m),
            confidence=self._confidence(scan),
            selected_sector=4,
            candidate_scores=list(histogram),
            smoothed_free_space=list(histogram),
            reason=(
                "V4 원래 경로 복귀를 확인 중입니다. "
                f"연속 확인 {self._rejoin_frames}/{self.rejoin_frames_required}프레임."
            ),
        )

    def _cruise(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
    ) -> LocalPlan:
        return LocalPlan(
            action="AI_NAVIGATION_V4_CRUISE_FORWARD",
            steering=0.0,
            throttle=self.cruise_throttle,
            risk=self._risk(distance_m),
            confidence=self._confidence(scan),
            selected_sector=4,
            candidate_scores=list(histogram),
            smoothed_free_space=list(histogram),
            reason=(f"V4 전방 {distance_m * 100:.1f}cm가 비어 있어 원래 경로를 그대로 직진합니다."),
        )

    def _turn_plan(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        distance_m: float,
        *,
        steering: float,
        action: str,
        reason: str,
    ) -> LocalPlan:
        return LocalPlan(
            action=action,
            steering=steering,
            throttle=self.turn_throttle,
            risk=self._risk(distance_m),
            confidence=self._confidence(scan),
            selected_sector=1 if steering < 0 else 7,
            candidate_scores=list(histogram),
            smoothed_free_space=list(histogram),
            reason=reason,
        )

    def _stop(
        self,
        scan: ScanResultV4,
        histogram: tuple[float, ...],
        *,
        reason: str,
    ) -> LocalPlan:
        return LocalPlan(
            action="STOP",
            steering=0.0,
            throttle=0.0,
            risk=1.0,
            confidence=self._confidence(scan),
            selected_sector=4,
            candidate_scores=list(histogram),
            smoothed_free_space=list(histogram),
            reason=reason,
        )

    def _enter_phase(self, phase: DetourPhaseV4) -> None:
        """Keep the leave-point bookkeeping, restart only the leg timer."""
        self._phase = phase
        self._odometry = DeadReckoningV4(
            heading_rad=self._odometry.heading_rad,
            lateral_m=self._odometry.lateral_m,
            forward_m=self._odometry.forward_m,
        )

    def _integrate(self, *, steering: float, throttle: float, dt_s: float) -> None:
        self._odometry = self._odometry.advance(
            steering=steering,
            throttle=throttle,
            dt_s=dt_s,
            turn_rate_rad_s=self.max_turn_rate_rad_s,
            speed_mps=self.max_speed_mps,
        )

    def _step_seconds(self) -> float:
        now = self._monotonic()
        if self._last_step_at is None:
            self._last_step_at = now
            return 0.0
        dt_s = min(max(0.0, now - self._last_step_at), self.max_step_s)
        self._last_step_at = now
        return dt_s

    def _scan_for_side(self, histogram: tuple[float, ...]) -> int:
        left = sum(histogram[0:3])
        right = sum(histogram[6:9])
        return -1 if left >= right else 1

    def _risk(self, distance_m: float) -> float:
        span = self.clear_distance_m - self.contact_distance_m
        return min(1.0, max(0.0, (self.clear_distance_m - distance_m) / span))

    @staticmethod
    def _confidence(scan: ScanResultV4) -> float:
        return min(1.0, max(0.0, float(scan.confidence)))

    @staticmethod
    def _histogram(scan: ScanResultV4) -> tuple[float, ...]:
        if len(scan.histogram) == 9:
            return tuple(min(1.0, max(0.0, float(value))) for value in scan.histogram)
        left, center, right = (
            min(1.0, max(0.0, float(value)))
            for value in (
                scan.left_free_score,
                scan.center_free_score,
                scan.right_free_score,
            )
        )
        return (left,) * 3 + (center,) * 3 + (right,) * 3
