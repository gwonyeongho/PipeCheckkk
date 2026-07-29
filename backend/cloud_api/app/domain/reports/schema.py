from datetime import datetime

from pydantic import BaseModel


class ReportResponse(BaseModel):
    id: int
    session_id: int
    region: str
    robot_name: str
    robot_model: str
    operator_name: str
    operator_role: str
    inspection_date: str
    duration: str
    total_defect_count: int
    critical_defect_count: int
    summary: str
    generated_at: datetime
