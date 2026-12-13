from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Station, Track
from app.stations.client import StationClient, get_station_client
from app.stations.router import busy_station_ids, get_states

router = APIRouter()


class TrackOut(BaseModel):
    id: str  # e.g. "arm"
    name: str  # e.g. "Robotic Arm"
    level: str  # e.g. "Intermediate"
    available: bool  # true if at least one of its stations is free


async def free_station_ids(db: Session, stations: list[Station], client: StationClient) -> set[str]:
    """Stations whose robot reports "available" and that no student holds."""
    held = busy_station_ids(db, datetime.now(UTC))
    candidates = [s for s in stations if s.id not in held]
    states = await get_states(candidates, client)
    return {s.id for s, state in zip(candidates, states) if state == "available"}


@router.get("/tracks")
async def list_tracks(
    db: Session = Depends(get_db),
    client: StationClient = Depends(get_station_client),
) -> list[TrackOut]:
    tracks = list(db.scalars(select(Track).order_by(Track.position)))
    free = await free_station_ids(db, list(db.scalars(select(Station))), client)
    return [
        TrackOut(
            id=t.id,
            name=t.name,
            level=t.level,
            available=any(s.id in free for s in t.stations),
        )
        for t in tracks
    ]
