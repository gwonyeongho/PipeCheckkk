from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class DefectType(str, Enum):
    BLOCKAGE = "BLOCKAGE"
    CRACK = "CRACK"
    SURFACE_DAMAGE = "SURFACE_DAMAGE"
    DEBRIS = "DEBRIS"
    ROOT = "ROOT"
    OTHER = "OTHER"


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    WARNING = "WARNING"
    NORMAL = "NORMAL"


class RepairStatus(str, Enum):
    BEFORE = "BEFORE"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    NOT_NEEDED = "NOT_NEEDED"


class ReviewStatus(str, Enum):
    PENDING = "PENDING"
    REVIEWED = "REVIEWED"


class DefectCaptureRequest(BaseModel):
    defect_type: DefectType
    severity: Severity
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    blockage_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    approx_position_m: float | None = None
    snapshot_path: str
    detected_at: datetime | None = None

    @field_validator("defect_type", "severity", mode="before")
    @classmethod
    def normalize_enum(cls, value: object) -> object:
        if isinstance(value, str):
            return value.upper()
        return value


class DefectReviewUpdateRequest(BaseModel):
    repair_status: RepairStatus | None = None
    action_type: str | None = None
    review_status: ReviewStatus | None = None

    @field_validator("repair_status", "review_status", mode="before")
    @classmethod
    def normalize_enum(cls, value: object) -> object:
        if isinstance(value, str):
            return value.upper()
        return value


class DefectResponse(BaseModel):
    id: int
    session_id: int
    defect_type: DefectType
    severity: Severity
    confidence: float
    blockage_ratio: float | None
    approx_position_m: float | None
    snapshot_path: str
    repair_status: RepairStatus
    action_type: str | None = None
    review_status: ReviewStatus
    detected_at: datetime
