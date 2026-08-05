from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class SessionMode(str, Enum):
    AUTO = "AUTO"
    MANUAL = "MANUAL"


class SessionStatus(str, Enum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"


class DefectSummary(BaseModel):
    total: int = Field(default=0, ge=0)
    critical: int = Field(default=0, ge=0)
    warning: int = Field(default=0, ge=0)
    normal: int = Field(default=0, ge=0)


class PipeSpec(BaseModel):
    """조사 대상 관로의 제원.

    관로 대장에서 옮겨 적는 참조 정보이므로 앱이 관리하는 상태값(mode, status)과
    달리 자유 문자열로 둔다. 관로 대장을 별도 컬렉션(pipes)으로 분리하게 되면
    이 필드들이 그대로 옮겨가도록 이름을 맞춰 두었다.
    """

    pipe_no: str | None = Field(default=None, max_length=64)  # 관로번호
    pipe_category: str | None = Field(default=None, max_length=32)  # 구분 (관로/암거 등)
    pipe_type: str | None = Field(default=None, max_length=64)  # 관종 (PVC관, 흄관(HP) 등)
    diameter_mm: int | None = Field(default=None, ge=1, le=10000)  # 규격
    drainage_type: str | None = Field(default=None, max_length=32)  # 배수방식 (오수/우수/합류)
    pipe_length_m: float | None = Field(default=None, ge=0, le=100000)  # 연장


class SurveyRun(BaseModel):
    """주행 결과. 미주행거리는 연장 − 총주행거리로 계산해 저장한다."""

    survey_location: str | None = Field(default=None, max_length=256)  # 점검 위치(동·주소)
    # 그 동 안에서 실제로 점검한 구간. 「광주광역시 광산구 하남동 구간2」
    # 프론트의 「점검 기본 설정」에서 고른 값이 여기로 들어와 보고서에 실린다.
    inspection_section: str | None = Field(default=None, max_length=256)  # 점검 구간
    total_distance_m: float | None = Field(default=None, ge=0, le=100000)  # 총주행거리
    undriven_distance_m: float | None = Field(default=None, ge=0, le=100000)  # 미주행거리


class SessionCreateRequest(BaseModel):
    district_id: int
    priority_score_id: int | None = None
    robot_id: int
    approved_by: int | None = None
    mode: SessionMode
    pipe: PipeSpec | None = None
    survey: SurveyRun | None = None

    @field_validator("mode", mode="before")
    @classmethod
    def normalize_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.upper()
        return value


class SessionUpdateRequest(BaseModel):
    status: SessionStatus | None = None
    ended_at: datetime | None = None
    defect_summary: DefectSummary | None = None
    pipe: PipeSpec | None = None
    survey: SurveyRun | None = None

    @field_validator("status", mode="before")
    @classmethod
    def normalize_status(cls, value: object) -> object:
        if isinstance(value, str):
            return value.upper()
        return value


class SessionResponse(BaseModel):
    id: int
    district_id: int
    priority_score_id: int | None
    robot_id: int
    approved_by: int | None
    mode: SessionMode
    status: SessionStatus
    started_at: datetime
    ended_at: datetime | None
    defect_summary: DefectSummary
    pipe: PipeSpec = Field(default_factory=PipeSpec)
    survey: SurveyRun = Field(default_factory=SurveyRun)