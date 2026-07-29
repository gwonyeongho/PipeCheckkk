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


class SessionCreateRequest(BaseModel):
    district_id: int
    priority_score_id: int | None = None
    robot_id: int
    approved_by: int | None = None
    mode: SessionMode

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