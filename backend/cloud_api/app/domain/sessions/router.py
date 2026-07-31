from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, status
from pymongo import DESCENDING, ReturnDocument

from app.db.sequence import get_next_sequence
from app.domain.sessions.schema import (
    DefectSummary,
    PipeSpec,
    SessionCreateRequest,
    SessionResponse,
    SessionStatus,
    SessionUpdateRequest,
    SurveyRun,
)

router = APIRouter(
    prefix="/api/sessions",
    tags=["sessions"],
)


def convert_session(document: dict) -> SessionResponse:
    """MongoDB 내부 _id를 제거하고 프론트 응답 형식으로 변환합니다."""

    document.pop("_id", None)
    return SessionResponse.model_validate(document)


def derive_undriven_distance(pipe: dict, survey: dict) -> dict:
    """미주행거리 = 연장 − 총주행거리.

    호출자가 직접 넣어 준 값은 건드리지 않고, 연장과 총주행거리가 모두 있을 때만
    비어 있는 미주행거리를 채웁니다.
    """
    if survey.get("undriven_distance_m") is not None:
        return survey

    length = pipe.get("pipe_length_m")
    driven = survey.get("total_distance_m")
    if length is None or driven is None:
        return survey

    return {**survey, "undriven_distance_m": round(max(0.0, length - driven), 3)}


@router.post(
    "",
    response_model=SessionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_session(
    payload: SessionCreateRequest,
    request: Request,
) -> SessionResponse:
    database = request.app.state.database

    session_id = await get_next_sequence(
        database=database,
        sequence_name="sessions",
    )

    pipe = payload.pipe or PipeSpec()
    survey = payload.survey or SurveyRun()

    document = {
        "id": session_id,
        "district_id": payload.district_id,
        "priority_score_id": payload.priority_score_id,
        "robot_id": payload.robot_id,
        "approved_by": payload.approved_by,
        "mode": payload.mode.value,
        "status": SessionStatus.RUNNING.value,
        "started_at": datetime.now(timezone.utc),
        "ended_at": None,
        "defect_summary": DefectSummary().model_dump(),
        "pipe": pipe.model_dump(),
        "survey": derive_undriven_distance(pipe.model_dump(), survey.model_dump()),
    }

    await database.sessions.insert_one(document)

    return convert_session(document)


@router.get(
    "",
    response_model=list[SessionResponse],
)
async def get_sessions(
    request: Request,
) -> list[SessionResponse]:
    database = request.app.state.database

    cursor = (
        database.sessions
        .find({})
        .sort("started_at", DESCENDING)
        .limit(100)
    )

    documents = await cursor.to_list(length=100)

    return [
        convert_session(document)
        for document in documents
    ]


@router.get(
    "/{session_id}",
    response_model=SessionResponse,
)
async def get_session(
    session_id: int,
    request: Request,
) -> SessionResponse:
    database = request.app.state.database

    document = await database.sessions.find_one(
        {"id": session_id}
    )

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="점검 세션을 찾을 수 없습니다.",
        )

    return convert_session(document)


@router.patch(
    "/{session_id}",
    response_model=SessionResponse,
)
async def update_session(
    session_id: int,
    payload: SessionUpdateRequest,
    request: Request,
) -> SessionResponse:
    database = request.app.state.database

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True,
    )

    if payload.status is not None:
        update_data["status"] = payload.status.value

    if payload.defect_summary is not None:
        update_data["defect_summary"] = (
            payload.defect_summary.model_dump()
        )

    # pipe/survey는 점 표기로 펼쳐 부분 수정이 나머지 필드를 지우지 않게 한다.
    for group in ("pipe", "survey"):
        nested = update_data.pop(group, None)
        if not nested:
            continue
        for key, value in nested.items():
            update_data[f"{group}.{key}"] = value

    if (
        update_data.get("status")
        in {
            SessionStatus.COMPLETED.value,
            SessionStatus.ABORTED.value,
        }
        and "ended_at" not in update_data
    ):
        update_data["ended_at"] = datetime.now(timezone.utc)

    if not update_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="수정할 데이터가 없습니다.",
        )

    document = await database.sessions.find_one_and_update(
        {"id": session_id},
        {"$set": update_data},
        return_document=ReturnDocument.AFTER,
    )

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="점검 세션을 찾을 수 없습니다.",
        )

    # 연장과 총주행거리가 서로 다른 요청으로 채워질 수 있어 병합 뒤에 계산한다.
    survey = derive_undriven_distance(
        document.get("pipe") or {}, document.get("survey") or {}
    )
    if survey != (document.get("survey") or {}):
        await database.sessions.update_one(
            {"id": session_id},
            {"$set": {"survey.undriven_distance_m": survey["undriven_distance_m"]}},
        )
        document["survey"] = survey

    return convert_session(document)