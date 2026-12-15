import ast
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Run
from app.db.models import Session as LabSession
from app.realtime.hub import Hub, get_hub
from app.stations.client import StationClient, StationUnavailable, get_station_client

router = APIRouter()

# Limits sent to the station for every run.
RUN_TIMEOUT_S = 60
RUN_MEMORY_MB = 256


class RunIn(BaseModel):
    code: str


class RunOut(BaseModel):
    run_id: str


class CodeError(BaseModel):
    line: int
    message: str


class CodeErrorsOut(BaseModel):
    errors: list[CodeError]


def check_syntax(code: str) -> list[CodeError]:
    """Return syntax errors with line numbers. Empty list means the code parses."""
    try:
        ast.parse(code)
    except SyntaxError as error:
        return [CodeError(line=error.lineno or 1, message=error.msg)]
    except ValueError as error:  # e.g. null bytes in the code
        return [CodeError(line=1, message=str(error))]
    return []


def end_run(db: Session, run: Run, status: str) -> None:
    run.status = status
    run.ended_at = datetime.now(UTC)
    db.commit()


@router.post(
    "/sessions/{session_id}/runs",
    status_code=201,
    response_model=RunOut,
    responses={400: {"model": CodeErrorsOut, "description": "The code has syntax errors"}},
)
async def submit_run(
    session_id: str,
    body: RunIn,
    db: Session = Depends(get_db),
    client: StationClient = Depends(get_station_client),
    hub: Hub = Depends(get_hub),
) -> RunOut | JSONResponse:
    session = db.get(LabSession, session_id)
    if session is None:
        raise HTTPException(404, "Session not found.")
    ends_at = session.ends_at
    if ends_at.tzinfo is None:  # SQLite drops the time zone
        ends_at = ends_at.replace(tzinfo=UTC)
    if session.ended_at is not None or ends_at <= datetime.now(UTC):
        raise HTTPException(409, "This session has ended.")

    errors = check_syntax(body.code)
    if errors:
        return JSONResponse(
            status_code=400,
            content=CodeErrorsOut(errors=errors).model_dump(),
        )

    run = Run(session_id=session.id, code=body.code, status="running")
    db.add(run)
    db.commit()

    try:
        accepted, reason = await client.start_run(
            session.station.address, run.id, body.code, RUN_TIMEOUT_S, RUN_MEMORY_MB
        )
    except StationUnavailable:
        end_run(db, run, "error")
        raise HTTPException(503, "The station isn't answering. Please try again.")
    if not accepted:
        end_run(db, run, "error")
        raise HTTPException(409, f"The station can't run this right now: {reason or 'unknown reason'}.")

    await hub.send(session.id, {"type": "run_started", "run_id": run.id})
    return RunOut(run_id=run.id)


@router.post("/runs/{run_id}/stop")
async def stop_run(
    run_id: str,
    db: Session = Depends(get_db),
    client: StationClient = Depends(get_station_client),
) -> dict[str, bool]:
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "Run not found.")
    if run.status != "running":
        raise HTTPException(409, f"This run isn't running (it is {run.status}).")

    try:
        ok = await client.stop_run(run.session.station.address, run.id)
    except StationUnavailable:
        raise HTTPException(503, "The station isn't answering. Please try again.")
    if not ok:
        raise HTTPException(502, "The station couldn't stop the run.")

    end_run(db, run, "stopped")
    return {"ok": True}
