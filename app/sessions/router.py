import asyncio
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Session as LabSession
from app.db.models import Station, User
from app.db.seed import FAKE_USER_EMAIL
from app.stations.client import StationClient, get_station_client
from app.stations.router import get_states, stations_in_order

router = APIRouter()

SESSION_LENGTH = timedelta(minutes=30)

# Two students joining at the same moment must not get the same station.
# This works while the backend runs as a single process (the default).
_assign_lock = asyncio.Lock()


class SessionIn(BaseModel):
    station_id: str | None = None  # leave out to get any free station


class SessionOut(BaseModel):
    session_id: str
    station_id: str
    robot_type: str
    ends_at: datetime
    video_url: str


def busy_station_ids(db: Session, now: datetime) -> set[str]:
    """Stations that already have a session that hasn't ended."""
    rows = db.scalars(
        select(LabSession.station_id).where(
            LabSession.ended_at.is_(None), LabSession.ends_at > now
        )
    )
    return set(rows)


@router.post("/sessions", status_code=201)
async def create_session(
    body: SessionIn | None = None,
    db: Session = Depends(get_db),
    client: StationClient = Depends(get_station_client),
) -> SessionOut:
    # Google sign-in comes later; until then everyone is the seeded fake user.
    user = db.scalar(select(User).where(User.email == FAKE_USER_EMAIL))
    if user is None:
        raise HTTPException(503, "No user found. Run the seed step: python -m app.db.seed")

    async with _assign_lock:
        now = datetime.now(UTC)
        busy = busy_station_ids(db, now)
        wanted = body.station_id if body else None
        if wanted is not None and db.get(Station, wanted) is None:
            raise HTTPException(404, "Station not found.")
        candidates = [
            s
            for s in db.scalars(stations_in_order())
            if s.id not in busy and (wanted is None or s.id == wanted)
        ]
        states = await get_states(candidates, client)
        station = next((s for s, state in zip(candidates, states) if state == "available"), None)
        if station is None:
            if wanted is not None:
                raise HTTPException(
                    409, "That station isn't free right now. Please pick another or try again soon."
                )
            raise HTTPException(409, "No station is free right now. Please try again in a few minutes.")

        session = LabSession(user_id=user.id, station_id=station.id, ends_at=now + SESSION_LENGTH)
        db.add(session)
        db.commit()

    return SessionOut(
        session_id=session.id,
        station_id=station.id,
        robot_type=station.robot_type,
        ends_at=now + SESSION_LENGTH,
        video_url=f"/video/{station.id}",  # placeholder until the camera stream exists
    )
