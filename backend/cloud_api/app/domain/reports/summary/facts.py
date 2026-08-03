"""Mongo 문서를 프롬프트에 넣어도 안전한 사실로 정제하고 상태등급을 계산한다.

숫자는 코드가, 문장은 모델이 만든다는 원칙을 여기서 지킨다. 등급은 보고서의
근거값이므로 모델이 판정하게 두지 않는다.
"""

from __future__ import annotations

import math
from typing import Any

from .models import DefectFact, DefectType, SessionFacts, Severity, StateGrades

# 프롬프트에 넣는 결함 수 상한. 초과분은 `dropped_defect_count`로 세어 보고하고
# 조용히 잘라내지 않는다.
MAX_PROMPT_DEFECTS = 30

# 구조적 결함은 관 자체의 손상, 운영적 결함은 통수 능력 저해로 분류한다.
STRUCTURAL_DEFECTS = frozenset({DefectType.CRACK, DefectType.SURFACE_DAMAGE})
OPERATIONAL_DEFECTS = frozenset({DefectType.BLOCKAGE, DefectType.DEBRIS, DefectType.ROOT})


def bounded_number(value: object, *, minimum: float, maximum: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return minimum
    if not math.isfinite(number):
        return minimum
    return min(maximum, max(minimum, number))


def _enum_or_default(value: object, enum_type: Any, default: Any) -> Any:
    if not isinstance(value, str):
        return default
    try:
        return enum_type(value.strip().upper())
    except ValueError:
        return default


def sanitize_snapshot_path(value: object) -> str | None:
    """Cloud API 자신의 media 경로만 통과시킨다.

    `snapshot_path`는 DB에서 오므로, 절대 URL이나 상위 경로 세그먼트가 섞이면 사진
    읽기를 임의 위치로 돌릴 수 있다. 사진을 열기 전에 `/media/` 하위로 제한한다.
    실제 디스크 경로 해석은 `document.resolve_media_file`이 한 번 더 검증한다.
    """
    if not isinstance(value, str):
        return None
    path = value.strip()
    if not path.startswith("/media/") or ".." in path or "//" in path[1:]:
        return None
    return path


def sanitize_defect(document: dict[str, Any]) -> DefectFact:
    """Mongo 결함 문서 1건을 허용 목록·범위로 죈 사실로 줄인다."""
    raw_ratio = document.get("blockage_ratio")
    raw_id = document.get("id")
    return DefectFact(
        defect_id=int(raw_id) if isinstance(raw_id, int) else None,
        defect_type=_enum_or_default(document.get("defect_type"), DefectType, DefectType.OTHER),
        severity=_enum_or_default(document.get("severity"), Severity, Severity.NORMAL),
        confidence=round(bounded_number(document.get("confidence"), minimum=0.0, maximum=1.0), 3),
        position_m=round(
            bounded_number(document.get("approx_position_m"), minimum=0.0, maximum=10000.0),
            1,
        ),
        blockage_ratio=(
            None
            if raw_ratio is None
            else round(bounded_number(raw_ratio, minimum=0.0, maximum=1.0), 3)
        ),
        snapshot_path=sanitize_snapshot_path(document.get("snapshot_path")),
    )


def build_session_facts(
    report: dict[str, Any],
    defects: list[dict[str, Any]],
    *,
    max_defects: int = MAX_PROMPT_DEFECTS,
) -> SessionFacts:
    """보고서 문서와 그 세션의 결함으로 프롬프트용 사실을 만든다.

    결함은 위치 순으로 정렬해 서술이 관로를 기점부터 훑을 수 있게 하고,
    `max_defects`에서 자른 뒤 나머지는 개수만 남긴다.
    """
    sanitized = sorted(
        (sanitize_defect(defect) for defect in defects),
        key=lambda defect: defect.position_m,
    )
    kept = sanitized[:max_defects]

    return SessionFacts(
        report_id=int(bounded_number(report.get("id"), minimum=0, maximum=1e12)),
        session_id=int(bounded_number(report.get("session_id"), minimum=0, maximum=1e12)),
        region=str(report.get("region") or "점검 구역"),
        survey_location=(
            str(report["survey_location"]) if report.get("survey_location") else None
        ),
        duration=str(report["duration"]) if report.get("duration") else None,
        defects=kept,
        dropped_defect_count=len(sanitized) - len(kept),
    )


def _grade_for(defects: list[DefectFact], categories: frozenset[DefectType]) -> int:
    """상태등급 0(결함 없음) ~ 5(매우 불량).

    NOTE: 환경부 하수관로 상태평가 기준으로 검증되지 않은 임시 규칙이다.
    실제 등급 산정 기준이 확정되면 이 함수만 교체하면 된다.
    """
    matched = [defect for defect in defects if defect.defect_type in categories]
    if not matched:
        return 0
    critical = sum(1 for defect in matched if defect.severity is Severity.CRITICAL)
    warning = sum(1 for defect in matched if defect.severity is Severity.WARNING)
    if critical:
        return 5 if critical >= 2 else 4
    if warning:
        return 3 if warning >= 2 else 2
    return 1


def compute_grades(facts: SessionFacts) -> StateGrades:
    return StateGrades(
        structural=_grade_for(facts.defects, STRUCTURAL_DEFECTS),
        operational=_grade_for(facts.defects, OPERATIONAL_DEFECTS),
    )


def allowed_distances(facts: SessionFacts) -> set[str]:
    """서술이 인용해도 되는 거리 값.

    환각 위치를 걸러내는 데 쓴다. 모델은 실제 결함 위치만 언급할 수 있다.
    """
    allowed: set[str] = set()
    for defect in facts.defects:
        allowed.add(f"{defect.position_m:g}")
        allowed.add(f"{defect.position_m:.1f}")
        allowed.add(str(int(defect.position_m)))
    return allowed
