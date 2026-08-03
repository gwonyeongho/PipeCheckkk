"""보고서 서술형 요약에 쓰는 내부 모델.

`ai/llm_report/models.py`를 백엔드로 옮긴 것이다. Cloud API는 GPU 머신에 닿을 수
없으므로, 모델 호출만 원격 API로 바꾸고 사실 정제·등급 산정·출력 검증은 여기서
그대로 수행한다.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class DefectType(StrEnum):
    CRACK = "CRACK"
    DEBRIS = "DEBRIS"
    ROOT = "ROOT"
    BLOCKAGE = "BLOCKAGE"
    SURFACE_DAMAGE = "SURFACE_DAMAGE"
    OTHER = "OTHER"


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    WARNING = "WARNING"
    NORMAL = "NORMAL"


class ObservationFailure(StrEnum):
    """사진을 읽지 못한 이유. 보고서에 그대로 남겨 원인을 추적할 수 있게 한다."""

    NO_SNAPSHOT = "NO_SNAPSHOT"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    IMAGE_FETCH_FAILED = "IMAGE_FETCH_FAILED"
    VALIDATION_REJECTED = "VALIDATION_REJECTED"
    INFERENCE_FAILED = "INFERENCE_FAILED"


class DefectFact(BaseModel):
    """프롬프트에 넣어도 안전한 필드만 남긴 결함 1건."""

    defect_id: int | None = None
    defect_type: DefectType
    severity: Severity
    confidence: float = Field(ge=0.0, le=1.0)
    position_m: float = Field(ge=0.0, le=10000.0)
    blockage_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    snapshot_path: str | None = None


class SessionFacts(BaseModel):
    """한 보고서를 서술하는 데 필요한, 애플리케이션이 확정한 사실."""

    report_id: int
    session_id: int
    region: str
    survey_location: str | None = None
    duration: str | None = None
    defects: list[DefectFact] = Field(default_factory=list)
    dropped_defect_count: int = Field(default=0, ge=0)

    @property
    def defect_total(self) -> int:
        return len(self.defects) + self.dropped_defect_count

    def count_by_severity(self, severity: Severity) -> int:
        return sum(1 for defect in self.defects if defect.severity is severity)


class StateGrades(BaseModel):
    """구조적 / 운영적 상태등급. 코드가 계산하며 모델은 인용만 한다."""

    structural: int = Field(ge=0, le=5)
    operational: int = Field(ge=0, le=5)


class ReportNarrative(BaseModel):
    """모델이 작성해도 되는 세션 단위 서술."""

    assessment: str
    recommendations: list[str] = Field(default_factory=list)


class DefectObservation(BaseModel):
    """결함별 판독 소견.

    `source`로 사진을 실제로 읽었는지(`vision`) 메타데이터만 썼는지(`metadata`)를
    구분한다. `metadata`일 때 `failure_code`가 사진을 읽지 못한 이유를 담는다.
    """

    defect_id: int | None = None
    position_m: float = Field(ge=0.0, le=10000.0)
    defect_type: DefectType
    severity: Severity
    description: str
    source: Literal["vision", "metadata"]
    failure_code: ObservationFailure | None = None


class ReportSummary(BaseModel):
    """`ReportSummaryUpdateRequest`로 그대로 옮겨 담을 수 있는 생성 결과."""

    assessment: str
    recommendations: list[str] = Field(default_factory=list)
    observations: list[DefectObservation] = Field(default_factory=list)
    grades: StateGrades
    vision_described_count: int = Field(default=0, ge=0)
    latency_ms: float = Field(ge=0.0)
    source_model: str
    status: Literal["ready", "fallback"]
