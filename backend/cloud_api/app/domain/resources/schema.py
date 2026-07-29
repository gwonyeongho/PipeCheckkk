from pydantic import BaseModel


class RobotResponse(BaseModel):
    id: int
    name: str
    model: str
    status: str


class OperatorResponse(BaseModel):
    id: int
    name: str
    role: str
