from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

# 조사목적은 현재 단일 사업으로 고정한다. 사업이 늘어나면 세션 입력값으로 옮긴다.
DEFAULT_SURVEY_PURPOSE = "노후 하수관로 점검"

# 양식 1면에 들어가는 결함 사진 수. 사진 67.3×50.5mm 기준 A4 세로에 4행이 맞다.
DEFECTS_PER_PAGE = 4


class DefectObservation(BaseModel):
    """ai/llm_report가 생성한 결함별 판독 소견."""

    defect_id: int | None = None
    position_m: float = Field(ge=0, le=10000)
    defect_type: str
    severity: str
    description: str
    source: Literal["vision", "metadata"] = "metadata"
    failure_code: str | None = None


class ReportSummaryUpdateRequest(BaseModel):
    """llm_report가 생성한 서술형 요약을 보고서에 붙인다."""

    assessment: str | None = Field(default=None, max_length=4000)
    recommendations: list[str] | None = Field(default=None, max_length=20)
    observations: list[DefectObservation] | None = Field(default=None, max_length=200)
    structural_grade: int | None = Field(default=None, ge=0, le=5)
    operational_grade: int | None = Field(default=None, ge=0, le=5)
    summary_model: str | None = Field(default=None, max_length=64)


class ReportResponse(BaseModel):
    id: int
    report_no: str
    session_id: int
    region: str
    survey_location: str | None = None
    survey_purpose: str = DEFAULT_SURVEY_PURPOSE
    robot_name: str
    robot_model: str
    operator_name: str
    operator_role: str
    inspection_date: str
    duration: str

    # 조사 시점의 관로 제원 스냅샷 — 이후 관로 대장이 바뀌어도 보고서는 당시 값을 유지한다.
    pipe_no: str | None = None
    pipe_category: str | None = None
    pipe_type: str | None = None
    diameter_mm: int | None = None
    drainage_type: str | None = None
    pipe_length_m: float | None = None
    total_distance_m: float | None = None
    undriven_distance_m: float | None = None

    total_defect_count: int
    critical_defect_count: int
    summary: str

    # llm_report가 채우는 서술형 부분. 요약을 돌리기 전에는 비어 있다.
    assessment: str | None = None
    recommendations: list[str] = Field(default_factory=list)
    observations: list[DefectObservation] = Field(default_factory=list)
    structural_grade: int | None = None
    operational_grade: int | None = None
    summary_model: str | None = None

    generated_at: datetime
