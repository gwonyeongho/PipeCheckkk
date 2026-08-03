"""상태등급 판정 — 환경부 「하수관로 CCTV 조사 지침」 제6장 기준.

이전에는 심각도 개수를 세는 임시 규칙이었다. 이 모듈은 지침의 실제 절차를 따른다.

    [1단계] 단위구간(본, pipe segment) — 구간 내 결함점수의 **최대값**으로 등급 판정
    [2단계] 조사구간(맨홀 대 맨홀)   — 단위구간 등급의 **평균값**, 소수 둘째자리 반올림

핵심 차이 세 가지.
- 결함점수의 **최대값**을 쓴다. 합산하지 않는다(지침 1.1.1).
- 조사구간 값은 **정수 등급이 아니라 점수 형태**다(지침 표 6.1). 2.75 같은 값이 나온다.
- 최저 등급은 **1등급**이다. 결함이 없으면 0점이고 0~9점은 1등급(매우 좋음)이다.
  0등급은 지침에 존재하지 않는다.

⚠️ **결함점수 배점표는 지침 제5장 「결함판독」에 있고, 아직 확보하지 못했다.**
아래 `_CONFIRMED_SCORES`는 제6장 표 6.5 산정 예시에서 실제로 확인된 값만 담았고,
나머지는 `_ESTIMATED_SCORES`로 분리해 표시했다. 제5장을 확보하면 두 표를 합쳐
`_CONFIRMED_SCORES` 하나로 정리하면 된다.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from .models import DefectFact, DefectType, SessionFacts, Severity

# 지침 표 6.3(구조적) · 표 6.4(운영적). 두 표의 점수 구간은 동일하다.
# (하한 점수, 등급, 상태, 정비시급성)
GRADE_BANDS: tuple[tuple[int, int, str, str], ...] = (
    (70, 5, "매우 나쁨", "매우높음"),
    (40, 4, "나쁨", "높음"),
    (20, 3, "보통", "보통"),
    (10, 2, "좋음", "낮음"),
    (0, 1, "매우 좋음", "낮음"),
)

MIN_GRADE = 1
MAX_GRADE = 5
MAX_DEFECT_SCORE = 100

# 지침 표 6.5 산정 예시에서 확인된 결함점수. 우리 결함 종류로 대응시킨 것이다.
#   CL(균열-길이)   소 4  · 중 12
#   SD(표면손상)    중 30
#   DS(퇴적-토사)   소 3  · DE(퇴적) 중 15
#   TO(임시 장애물) 대 50
_CONFIRMED_SCORES: dict[tuple[DefectType, Severity], int] = {
    (DefectType.CRACK, Severity.NORMAL): 4,
    (DefectType.CRACK, Severity.WARNING): 12,
    (DefectType.SURFACE_DAMAGE, Severity.WARNING): 30,
    (DefectType.DEBRIS, Severity.NORMAL): 3,
    (DefectType.DEBRIS, Severity.WARNING): 15,
    (DefectType.BLOCKAGE, Severity.CRITICAL): 50,
}

# 확인되지 못한 칸. 같은 결함의 소/중/대가 등급 구간을 한 단계씩 올라가는 패턴
# (CL 4→12, DS 3→15)에 맞춰 해당 구간 안의 값으로 잡았다. **지침 확인 전까지 임시값이다.**
_ESTIMATED_SCORES: dict[tuple[DefectType, Severity], int] = {
    (DefectType.CRACK, Severity.CRITICAL): 30,
    (DefectType.SURFACE_DAMAGE, Severity.NORMAL): 10,
    (DefectType.SURFACE_DAMAGE, Severity.CRITICAL): 50,
    (DefectType.DEBRIS, Severity.CRITICAL): 40,
    (DefectType.BLOCKAGE, Severity.NORMAL): 15,
    (DefectType.BLOCKAGE, Severity.WARNING): 30,
    (DefectType.ROOT, Severity.NORMAL): 5,
    (DefectType.ROOT, Severity.WARNING): 15,
    (DefectType.ROOT, Severity.CRITICAL): 40,
    (DefectType.OTHER, Severity.NORMAL): 3,
    (DefectType.OTHER, Severity.WARNING): 12,
    (DefectType.OTHER, Severity.CRITICAL): 30,
}

DEFECT_SCORES: dict[tuple[DefectType, Severity], int] = {
    **_ESTIMATED_SCORES,
    **_CONFIRMED_SCORES,
}

# 지침 1.1.1: 구조적 / 운영적 결함을 나눠 각각 판정한다.
STRUCTURAL_DEFECTS = frozenset({DefectType.CRACK, DefectType.SURFACE_DAMAGE})
OPERATIONAL_DEFECTS = frozenset({DefectType.BLOCKAGE, DefectType.DEBRIS, DefectType.ROOT})

# 단위구간(본) 길이. 지침 1.1.1은 본단위를 쓰되, 이음부를 육안으로 못 찾으면
# "관종과 관경을 확인하고 해당 규격에서 일반적으로 사용하는 길이를 차용"하라고 한다.
# 우리 CCTV에는 이음부 검출이 없으므로 관종으로 추정한다. **표준 길이는 확인이 필요하다.**
SEGMENT_LENGTH_BY_PIPE_TYPE: dict[str, float] = {
    "흄관": 2.5,
    "HP": 2.5,
    "콘크리트": 2.5,
    "PVC": 4.0,
    "VG1": 4.0,
    "PE": 6.0,
}
DEFAULT_SEGMENT_LENGTH_M = 2.5


def defect_score(defect: DefectFact) -> int:
    """결함 1건의 결함점수. 표에 없으면 0으로 두어 등급을 부풀리지 않는다."""
    return DEFECT_SCORES.get((defect.defect_type, defect.severity), 0)


def is_score_estimated(defect: DefectFact) -> bool:
    """이 결함의 배점이 지침 확인값이 아니라 임시 추정값인지."""
    return (defect.defect_type, defect.severity) in _ESTIMATED_SCORES


def grade_for_score(score: float) -> int:
    """결함점수 최대값 → 상태등급 1~5 (지침 표 6.3 / 6.4)."""
    bounded = max(0.0, min(float(MAX_DEFECT_SCORE), float(score)))
    for threshold, grade, _state, _urgency in GRADE_BANDS:
        if bounded >= threshold:
            return grade
    return MIN_GRADE


def grade_state(grade: int) -> str:
    for _threshold, value, state, _urgency in GRADE_BANDS:
        if value == grade:
            return state
    return "판정 불가"


def grade_urgency(grade: int) -> str:
    for _threshold, value, _state, urgency in GRADE_BANDS:
        if value == grade:
            return urgency
    return "판정 불가"


def segment_length_for(pipe_type: str | None) -> float:
    """관종 문자열에서 단위구간 길이를 추정한다. 예: "흄관(HP)" → 2.5"""
    if not pipe_type:
        return DEFAULT_SEGMENT_LENGTH_M
    for keyword, length in SEGMENT_LENGTH_BY_PIPE_TYPE.items():
        if keyword in pipe_type:
            return length
    return DEFAULT_SEGMENT_LENGTH_M


class SegmentGrade(BaseModel):
    """단위구간(본) 하나의 판정 결과."""

    index: int = Field(ge=1)
    start_m: float = Field(ge=0.0)
    end_m: float = Field(ge=0.0)
    structural_score: int = Field(ge=0, le=MAX_DEFECT_SCORE)
    structural_grade: int = Field(ge=MIN_GRADE, le=MAX_GRADE)
    operational_score: int = Field(ge=0, le=MAX_DEFECT_SCORE)
    operational_grade: int = Field(ge=MIN_GRADE, le=MAX_GRADE)
    defect_count: int = Field(default=0, ge=0)


def build_segments(
    facts: SessionFacts, *, pipe_type: str | None = None, pipe_length_m: float | None = None
) -> list[SegmentGrade]:
    """결함을 단위구간으로 묶고 구간별 등급을 판정한다(지침 1단계).

    각 구간은 그 구간 안 결함점수의 **최대값**으로 등급을 받는다. 결함이 없는 구간도
    1등급으로 포함해야 2단계 평균이 맞는다 — 결함 있는 구간만 평균하면 값이 부풀려진다.
    """
    length = segment_length_for(pipe_type)

    # 관로 연장이 있으면 그것으로 구간 수를 정한다. 없으면 결함이 나온 곳까지만 본다.
    span = pipe_length_m if pipe_length_m and pipe_length_m > 0 else None
    if span is None:
        furthest = max((defect.position_m for defect in facts.defects), default=0.0)
        span = max(furthest, length)
    total = max(1, int((span - 1e-9) // length) + 1)

    buckets: list[list[DefectFact]] = [[] for _ in range(total)]
    for defect in facts.defects:
        index = min(total - 1, int(defect.position_m // length))
        buckets[index].append(defect)

    segments: list[SegmentGrade] = []
    for index, defects in enumerate(buckets):
        structural = max(
            (defect_score(d) for d in defects if d.defect_type in STRUCTURAL_DEFECTS), default=0
        )
        operational = max(
            (defect_score(d) for d in defects if d.defect_type in OPERATIONAL_DEFECTS), default=0
        )
        segments.append(
            SegmentGrade(
                index=index + 1,
                start_m=round(index * length, 2),
                end_m=round((index + 1) * length, 2),
                structural_score=structural,
                structural_grade=grade_for_score(structural),
                operational_score=operational,
                operational_grade=grade_for_score(operational),
                defect_count=len(defects),
            )
        )
    return segments


def average_grade(values: list[int]) -> float:
    """조사구간 상태점수 — 단위구간 등급의 평균, 소수 둘째자리 반올림(지침 표 6.1)."""
    if not values:
        return float(MIN_GRADE)
    return round(sum(values) / len(values), 2)
