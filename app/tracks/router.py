from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Station, Track
from app.stations.router import busy_station_ids
from app.stations.tracker import StationTracker, get_tracker

router = APIRouter()


class TrackOut(BaseModel):
    id: str  # e.g. "arm"
    name: str  # e.g. "Robotic Arm"
    level: str  # e.g. "Intermediate"
    available: bool  # true if at least one of its stations is free


def free_station_ids(db: Session, stations: list[Station], tracker: StationTracker) -> set[str]:
    """Stations whose robot reports "available", that no student holds and that aren't resetting
    or faulty."""
    busy = busy_station_ids(db)
    return {s.id for s in stations if s.id not in busy and tracker.state(s.id) == "available"}


@router.get("/tracks")
async def list_tracks(
    db: Session = Depends(get_db),
    tracker: StationTracker = Depends(get_tracker),
) -> list[TrackOut]:
    tracks = list(db.scalars(select(Track).order_by(Track.position)))
    free = free_station_ids(db, list(db.scalars(select(Station))), tracker)
    return [
        TrackOut(
            id=t.id,
            name=t.name,
            level=t.level,
            available=any(s.id in free for s in t.stations),
        )
        for t in tracks
    ]
