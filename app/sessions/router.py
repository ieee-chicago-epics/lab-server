import asyncio
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Session as LabSession
from app.db.models import Track, User
from app.db.seed import FAKE_USER_EMAIL
from app.realtime.hub import Hub, get_hub
from app.sessions.ending import end_session
from app.stations.client import StationClient, get_station_client
from app.stations.router import stations_in_order
from app.stations.tracker import StationTracker, get_tracker
from app.tracks.router import free_station_ids

router = APIRouter()

SESSION_LENGTH = timedelta(minutes=30)

# Two students joining at the same moment must not get the same station.
# This works while the backend runs as a single process (the default).
_assign_lock = asyncio.Lock()


class SessionIn(BaseModel):
    track_id: str | None = None  # e.g. "arm"; leave out to get any free station


class SessionOut(BaseModel):
    session_id: str
    station_id: str
    robot_type: str  # track id
    track_name: str
    ends_at: datetime
    video_url: str


@router.post("/sessions", status_code=201)
async def create_session(
    body: SessionIn | None = None,
    db: Session = Depends(get_db),
    tracker: StationTracker = Depends(get_tracker),
) -> SessionOut:
    # Google sign-in comes later; until then everyone is the seeded fake user.
    user = db.scalar(select(User).where(User.email == FAKE_USER_EMAIL))
    if user is None:
        raise HTTPException(503, "No user found. Run the seed step: python -m app.db.seed")

    async with _assign_lock:
        now = datetime.now(UTC)
        wanted = body.track_id if body else None
        track = db.get(Track, wanted) if wanted is not None else None
        if wanted is not None and track is None:
            raise HTTPException(404, "Track not found.")

        stations = [
            s for s in db.scalars(stations_in_order()) if wanted is None or s.robot_type == wanted
        ]
        free = free_station_ids(db, stations, tracker)
        station = next((s for s in stations if s.id in free), None)
        if station is None:
            if track is not None:
                raise HTTPException(
                    409, f"No {track.name} is free right now. Please pick another or try again soon."
                )
            raise HTTPException(409, "No station is free right now. Please try again in a few minutes.")

        session = LabSession(user_id=user.id, station_id=station.id, ends_at=now + SESSION_LENGTH)
        db.add(session)
        db.commit()

    return SessionOut(
        session_id=session.id,
        station_id=station.id,
        robot_type=station.robot_type,
        track_name=station.track.name,
        ends_at=now + SESSION_LENGTH,
        video_url=f"/video/{station.id}",  # placeholder until the camera stream exists
    )


@router.post("/sessions/{session_id}/end")
async def leave_session(
    session_id: str,
    db: Session = Depends(get_db),
    client: StationClient = Depends(get_station_client),
    hub: Hub = Depends(get_hub),
) -> dict[str, bool]:
    """The student leaves early. Ending a session that already ended is fine."""
    session = db.get(LabSession, session_id)
    if session is None:
        raise HTTPException(404, "Session not found.")
    await end_session(db, session, client, hub, "left")
    return {"ok": True}
