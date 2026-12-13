import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.database import get_db
from app.db.models import Base, Station
from app.db.models import Session as LabSession
from app.db.seed import seed
from app.main import app
from app.stations.client import StationClient, get_station_client


class FakeStationClient:
    """Pretends to be the stations. Maps address -> state; unknown addresses are offline."""

    def __init__(self, states: dict[str, str]) -> None:
        self.states = states

    async def get_state(self, address: str) -> str:
        return self.states.get(address, "offline")


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as session:
        seed(session)

    def override_get_db():
        with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with SessionLocal() as session:
        yield session
    app.dependency_overrides.clear()


@pytest.fixture
def stations(db):
    """Set what each station answers. arm-1 is at http://localhost:8001 (from the seed)."""

    def set_states(states: dict[str, str]) -> None:
        app.dependency_overrides[get_station_client] = lambda: FakeStationClient(states)

    return set_states


client = TestClient(app)


def test_list_stations_shows_status(stations):
    stations({"http://localhost:8001": "available"})

    response = client.get("/stations")

    assert response.status_code == 200
    assert response.json() == [{"id": "arm-1", "robot_type": "arm", "status": "available"}]


def test_list_stations_shows_offline_when_station_does_not_answer(stations):
    stations({})

    response = client.get("/stations")

    assert response.json() == [{"id": "arm-1", "robot_type": "arm", "status": "offline"}]


def test_create_session_on_free_station(db, stations):
    stations({"http://localhost:8001": "available"})

    response = client.post("/sessions")

    assert response.status_code == 201
    body = response.json()
    assert body["station_id"] == "arm-1"
    assert body["robot_type"] == "arm"
    assert body["video_url"]
    ends_at = datetime.fromisoformat(body["ends_at"])
    assert timedelta(minutes=29) < ends_at - datetime.now(UTC) <= timedelta(minutes=30)
    assert db.get(LabSession, body["session_id"]) is not None


def test_create_session_skips_busy_and_offline_stations(db, stations):
    db.add(Station(id="arm-2", robot_type="arm", address="http://localhost:8002"))
    db.add(Station(id="arm-3", robot_type="arm", address="http://localhost:8003"))
    db.commit()
    stations({"http://localhost:8001": "running", "http://localhost:8003": "available"})

    response = client.post("/sessions")

    assert response.status_code == 201
    assert response.json()["station_id"] == "arm-3"


def test_create_session_fails_when_no_station_is_free(stations):
    stations({"http://localhost:8001": "running"})

    response = client.post("/sessions")

    assert response.status_code == 409
    assert "No station is free" in response.json()["detail"]


def test_station_with_active_session_is_not_given_out_twice(db, stations):
    stations({"http://localhost:8001": "available"})

    first = client.post("/sessions")
    second = client.post("/sessions")

    assert first.status_code == 201
    assert second.status_code == 409
    assert len(db.scalars(select(LabSession)).all()) == 1


# StationClient against fake HTTP responses


def make_client(handler) -> StationClient:
    return StationClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        (lambda req: httpx.Response(200, json={"station_id": "arm-1", "state": "resetting"}), "resetting"),
        (lambda req: httpx.Response(500), "offline"),
        (lambda req: httpx.Response(200, text="not json"), "offline"),
        (lambda req: httpx.Response(200, json=["not", "an", "object"]), "offline"),
        (lambda req: httpx.Response(200, json={"state": None}), "offline"),
    ],
)
def test_station_client_get_state(handler, expected):
    assert asyncio.run(make_client(handler).get_state("http://station")) == expected


def test_station_client_offline_when_unreachable():
    def refuse(request):
        raise httpx.ConnectError("connection refused")

    assert asyncio.run(make_client(refuse).get_state("http://station")) == "offline"
