import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Station
from app.stations.client import StationClient, get_station_client

router = APIRouter()


class StationOut(BaseModel):
    id: str
    robot_type: str
    status: str


async def get_states(stations: list[Station], client: StationClient) -> list[str]:
    """Ask all stations for their state at the same time."""
    return await asyncio.gather(*(client.get_state(s.address) for s in stations))


@router.get("/stations")
async def list_stations(
    db: Session = Depends(get_db),
    client: StationClient = Depends(get_station_client),
) -> list[StationOut]:
    stations = list(db.scalars(select(Station).order_by(Station.id)))
    states = await get_states(stations, client)
    return [
        StationOut(id=s.id, robot_type=s.robot_type, status=state)
        for s, state in zip(stations, states)
    ]
