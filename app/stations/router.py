import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import Select, select
from sqlalchemy.orm import Session, joinedload

from app.db.database import get_db
from app.db.models import Session as LabSession
from app.db.models import Station, Track
from app.stations.client import StationClient, get_station_client

router = APIRouter()


class StationOut(BaseModel):
    id: str
    robot_type: str  # track id, e.g. "arm"
    track_name: str  # e.g. "Robotic Arm"
    level: str  # e.g. "Entry"
    status: str  # a station state, or "in_use" when a student holds it


def stations_in_order() -> Select[tuple[Station]]:
    """All stations, in track order (easiest first), then by id."""
    return (
        select(Station)
        .join(Station.track)
        .options(joinedload(Station.track))
        .order_by(Track.position, Station.id)
    )


def busy_station_ids(db: Session, now: datetime) -> set[str]:
    """Stations that already have a session that hasn't ended."""
    rows = db.scalars(
        select(LabSession.station_id).where(
            LabSession.ended_at.is_(None), LabSession.ends_at > now
        )
    )
    return set(rows)


async def get_states(stations: list[Station], client: StationClient) -> list[str]:
    """Ask all stations for their state at the same time."""
    return await asyncio.gather(*(client.get_state(s.address) for s in stations))


@router.get("/stations")
async def list_stations(
    db: Session = Depends(get_db),
    client: StationClient = Depends(get_station_client),
) -> list[StationOut]:
    stations = list(db.scalars(stations_in_order()))
    states = await get_states(stations, client)
    # A robot can be idle while a student holds it; show that as "in_use".
    held = busy_station_ids(db, datetime.now(UTC))
    states = [
        "in_use" if s.id in held and state == "available" else state
        for s, state in zip(stations, states)
    ]
    return [
        StationOut(
            id=s.id,
            robot_type=s.robot_type,
            track_name=s.track.name,
            level=s.track.level,
            status=state,
        )
        for s, state in zip(stations, states)
    ]
