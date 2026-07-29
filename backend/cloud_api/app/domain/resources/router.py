from fastapi import APIRouter, Request

from app.domain.resources.schema import OperatorResponse, RobotResponse

router = APIRouter(prefix="/api", tags=["resources"])


@router.get("/robots", response_model=list[RobotResponse])
async def get_robots(request: Request) -> list[RobotResponse]:
    database = request.app.state.database
    documents = await database.robots.find({}).to_list(length=100)
    return [RobotResponse.model_validate(document) for document in documents]


@router.get("/operators", response_model=list[OperatorResponse])
async def get_operators(request: Request) -> list[OperatorResponse]:
    database = request.app.state.database
    documents = await database.operators.find({}).to_list(length=100)
    return [OperatorResponse.model_validate(document) for document in documents]
