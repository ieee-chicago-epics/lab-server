import asyncio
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


def busy_station_ids(db: Session) -> set[str]:
    """Stations a student holds, or that are still being reset after a session.

    A session whose time is up holds its station until it is ended (within a few seconds),
    so the station is never handed out before its reset starts.
    """
    held = db.scalars(select(LabSession.station_id).where(LabSession.ended_at.is_(None)))
    resetting = db.scalars(select(Station.id).where(Station.reset_status.is_not(None)))
    return set(held) | set(resetting)


async def get_states(stations: list[Station], client: StationClient) -> list[str]:
    """Ask all stations for their state at the same time."""
    return await asyncio.gather(*(client.get_state(s.address) for s in stations))


def shown_status(db: Session, station: Station, state: str) -> str:
    """What admins see: the backend's own view first, then the robot's state."""
    if station.reset_status == "failed":
        return "needs_attention"
    if station.reset_status == "resetting":
        return "resetting"
    held = db.scalar(
        select(LabSession.id).where(
            LabSession.station_id == station.id, LabSession.ended_at.is_(None)
        )
    )
    # A robot can be idle while a student holds it; show that as "in_use".
    return "in_use" if held and state == "available" else state


@router.get("/stations")
async def list_stations(
    db: Session = Depends(get_db),
    client: StationClient = Depends(get_station_client),
) -> list[StationOut]:
    stations = list(db.scalars(stations_in_order()))
    states = await get_states(stations, client)
    states = [shown_status(db, s, state) for s, state in zip(stations, states)]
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
