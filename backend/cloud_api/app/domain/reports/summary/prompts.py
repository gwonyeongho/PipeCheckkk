"""프롬프트 구성과 모델 출력 검증.

모델이 무엇을 볼 수 있는지(payload)와 무엇을 통과시킬지(parse)를 한곳에 둔다.
검증에 걸리면 `ValueError`를 던지고, 호출부가 그 조각만 규칙 기반으로 강등한다.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.domain.reports.document import DEFECT_TYPE_LABELS, SEVERITY_LABELS

from .facts import allowed_distances
from .models import (
    DefectFact,
    DefectObservation,
    ReportNarrative,
    SessionFacts,
    StateGrades,
)

# 개조식(명사형 종결) — 관공서 조사보고서 문체.
_STYLE_RULE = (
    "문장은 개조식으로 끝낸다. '확인됨', '산정됨', '관찰됨', '검토 필요'처럼 "
    "명사형으로 종결하고, '확인되었다', '~한다', '~습니다' 같은 평서형 종결은 쓰지 않는다. "
)

NARRATIVE_SYSTEM_PROMPT = (
    "너는 하수관로 점검 보고서의 종합 평가 문단 작성기다. "
    "입력 JSON에 있는 사실만 사용해 한국어로 작성한다. "
    "assessment는 관로 상태를 서술하는 3~5문장으로 쓰고, "
    "recommendations는 조치 권고를 1~4개 항목으로 각각 한 문장씩 쓴다. "
    + _STYLE_RULE
    + "입력에 없는 거리, 수치, 결함 종류, 관 규격, 맨홀 정보를 만들지 않는다. "
    "상태등급은 이미 계산되어 입력으로 주어지므로 다시 판정하지 않고 그대로 인용한다. "
    "보고서 문체를 유지하고 이모지나 마크다운 기호를 쓰지 않는다. "
    '반드시 {"assessment":"평가 문단","recommendations":["권고1","권고2"]} JSON만 출력한다.'
)

DEFECT_SYSTEM_PROMPT = (
    "너는 하수관로 내부 CCTV 결함 사진의 판독 소견 작성기다. "
    "첨부된 사진을 보고 관찰되는 상태를 한국어 2~4문장으로 기술한다. "
    "결함의 종류·위치·심각도는 입력 JSON에 확정된 값으로 주어지므로 그것을 전제로 기술하고, "
    "다른 종류의 결함으로 판정하지 않는다. "
    + _STYLE_RULE
    + "결함이 화면에서 차지하는 면적 비율을 반드시 정수 퍼센트로 명시하고 "
    "'화면 면적의 40%(육안 추정)'처럼 육안 추정임을 함께 표기한다. "
    "결함의 위치도 '화면 하부 좌측', '관 상부 12시 방향'처럼 구체적으로 기술한다. "
    "'상당 부분', '대부분', '다수', '약간', '조금' 같은 모호한 표현을 쓰지 않고 "
    "수치나 구체적 위치로 대신한다. "
    "사진에서 실제로 보이는 것만 기술한다. 관 규격, 관종, 맨홀 정보, 거리 수치는 "
    "입력에 있는 것 외에 만들지 않는다. "
    "입력에 폐색률이 주어졌다면 그 값은 측정값이므로 화면 면적 추정치와 구분해 인용한다. "
    "보수 공법을 단정하지 않고 관찰 소견만 남긴다. "
    "이모지나 마크다운 기호를 쓰지 않는다. "
    '반드시 {"description":"판독 소견"} JSON만 출력한다.'
)

_FORBIDDEN_PHRASES = ("하세요", "하십시오", "해주세요", "바랍니다")
_MARKDOWN_MARKERS = ("**", "##", "- ", "* ")
# "25.8m"는 잡고 "40%"는 넘긴다 — 퍼센트 뒤 m가 붙는 경우가 없으므로 안전.
_DISTANCE_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*m\b")
# 평서형 종결("~다." / 문장 끝 "~다") 탐지 — 개조식 위반 신호.
_DECLARATIVE_PATTERN = re.compile(r"다\s*[.!?]|다\s*$")
# 판독 소견은 면적 비율을 수치로 남겨야 한다.
_PERCENT_PATTERN = re.compile(r"\d+\s*%")
# 정량 표현을 대체해 버리는 모호어. "약 40%"의 '약'과 충돌하지 않도록 '약간'만 잡는다.
_VAGUE_QUANTIFIERS = ("상당", "대부분", "다수", "약간", "조금", "많은 양")

MIN_ASSESSMENT_CHARS = 30
MAX_ASSESSMENT_CHARS = 1200
MAX_RECOMMENDATION_CHARS = 200
MAX_RECOMMENDATIONS = 6
MIN_DESCRIPTION_CHARS = 15
MAX_DESCRIPTION_CHARS = 400


def _reject_shared_style_violations(text: str, allowed_positions: set[str]) -> None:
    """모델이 쓴 모든 문자열에 공통으로 거는 검사."""
    if any(phrase in text for phrase in _FORBIDDEN_PHRASES):
        raise ValueError("모델 출력에 지시형 표현이 있음")
    if any(marker in text for marker in _MARKDOWN_MARKERS):
        raise ValueError("모델 출력에 마크다운 기호가 있음")
    if _DECLARATIVE_PATTERN.search(text):
        raise ValueError("모델 출력이 개조식이 아닌 평서형으로 종결됨")

    cited = {match.group(1) for match in _DISTANCE_PATTERN.finditer(text)}
    invented = {value for value in cited if value not in allowed_positions}
    if invented:
        raise ValueError(f"모델이 존재하지 않는 위치를 인용함: {sorted(invented)}")


def first_json_object(text: str) -> dict[str, Any] | None:
    """응답 어디에 있든 첫 JSON 객체를 꺼낸다.

    코드펜스나 앞뒤 설명이 붙어 와도 파싱되게 하려는 것이다.
    """
    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            payload, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def build_narrative_payload(facts: SessionFacts, grades: StateGrades) -> dict[str, Any]:
    """모델에게 보여줄 세션 데이터. 여기 없는 값은 모델도 알 수 없다."""
    payload: dict[str, Any] = {
        "region": facts.region,
        "defectTotal": facts.defect_total,
        "omittedDefectCount": facts.dropped_defect_count,
        "structuralGrade": grades.structural,
        "operationalGrade": grades.operational,
        "defects": [
            {
                "positionM": defect.position_m,
                "type": DEFECT_TYPE_LABELS[defect.defect_type.value],
                "severity": SEVERITY_LABELS[defect.severity.value],
                "confidence": defect.confidence,
                **(
                    {"blockageRatio": defect.blockage_ratio}
                    if defect.blockage_ratio is not None
                    else {}
                ),
            }
            for defect in facts.defects
        ],
    }
    if facts.survey_location:
        payload["surveyLocation"] = facts.survey_location
    if facts.duration:
        payload["duration"] = facts.duration
    return payload


def build_defect_payload(defect: DefectFact) -> dict[str, Any]:
    """사진 1장을 판독할 때 전제로 깔아 주는 확정값."""
    payload: dict[str, Any] = {
        "positionM": defect.position_m,
        "type": DEFECT_TYPE_LABELS[defect.defect_type.value],
        "severity": SEVERITY_LABELS[defect.severity.value],
        "confidence": defect.confidence,
    }
    if defect.blockage_ratio is not None:
        payload["blockageRatio"] = defect.blockage_ratio
    return payload


def parse_narrative_text(text: str, *, facts: SessionFacts) -> ReportNarrative:
    """세션 단위 서술 JSON을 꺼내 검증한다.

    쓸 수 없는 출력은 전부 `ValueError`로 막아, 호출부가 잘못되거나 환각이 섞인
    요약을 저장하는 대신 규칙 기반으로 내려갈 수 있게 한다.
    """
    payload = first_json_object(text)
    if payload is None:
        raise ValueError("응답에서 JSON 서술을 찾지 못함")

    assessment = str(payload.get("assessment", "")).strip()
    if len(assessment) < MIN_ASSESSMENT_CHARS:
        raise ValueError("종합 평가가 비었거나 너무 짧음")
    if len(assessment) > MAX_ASSESSMENT_CHARS:
        raise ValueError("종합 평가가 길이 제한을 넘음")

    raw_recommendations = payload.get("recommendations", [])
    if not isinstance(raw_recommendations, list):
        raise ValueError("recommendations는 배열이어야 함")
    recommendations = [str(item).strip() for item in raw_recommendations if str(item).strip()]
    if len(recommendations) > MAX_RECOMMENDATIONS:
        raise ValueError("조치 권고 항목이 너무 많음")
    if any(len(item) > MAX_RECOMMENDATION_CHARS for item in recommendations):
        raise ValueError("조치 권고 항목이 길이 제한을 넘음")

    combined = " ".join([assessment, *recommendations])
    _reject_shared_style_violations(combined, allowed_distances(facts))

    return ReportNarrative(assessment=assessment, recommendations=recommendations)


def parse_defect_description_text(text: str, *, defect: DefectFact) -> DefectObservation:
    """사진 판독 1건을 꺼내 검증한다.

    공통 문체 검사에 더해, 소견이 주어진 결함 종류를 반드시 언급해야 한다. 다른
    결함으로 흘러가는 것이 이 경로의 주된 실패 유형이고, 종류 언급 여부가 가장 싼
    검사다. 거리는 해당 결함 자신의 위치만 허용한다.
    """
    payload = first_json_object(text)
    if payload is None:
        raise ValueError("응답에서 JSON 소견을 찾지 못함")

    description = str(payload.get("description", "")).strip()
    if len(description) < MIN_DESCRIPTION_CHARS:
        raise ValueError("판독 소견이 비었거나 너무 짧음")
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise ValueError("판독 소견이 길이 제한을 넘음")

    expected_label = DEFECT_TYPE_LABELS[defect.defect_type.value]
    if expected_label not in description:
        raise ValueError(f"소견이 확정된 결함 종류를 언급하지 않음: {expected_label}")

    vague = [word for word in _VAGUE_QUANTIFIERS if word in description]
    if vague:
        raise ValueError(f"소견에 모호한 표현이 있음: {vague}")
    if not _PERCENT_PATTERN.search(description):
        raise ValueError("소견이 결함 면적 비율을 퍼센트로 명시하지 않음")

    permitted = {f"{defect.position_m:g}", f"{defect.position_m:.1f}", str(int(defect.position_m))}
    _reject_shared_style_violations(description, permitted)

    return DefectObservation(
        defect_id=defect.defect_id,
        position_m=defect.position_m,
        defect_type=defect.defect_type,
        severity=defect.severity,
        description=description,
        source="vision",
    )
