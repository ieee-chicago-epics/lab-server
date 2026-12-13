import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import Session as LabSession
from app.main import app
from app.stations.client import StationClient


client = TestClient(app)


def test_list_stations_shows_status(stations):
    stations({"http://localhost:8001": "available"})

    response = client.get("/stations")

    assert response.status_code == 200
    assert response.json() == [
        {
            "id": "mbot-1",
            "robot_type": "mbot",
            "track_name": "Maze Robot",
            "level": "Entry",
            "status": "offline",
        },
        {
            "id": "arm-1",
            "robot_type": "arm",
            "track_name": "Robotic Arm",
            "level": "Intermediate",
            "status": "available",
        },
        {
            "id": "vehicle-1",
            "robot_type": "vehicle",
            "track_name": "Self-Driving Vehicle",
            "level": "Advanced",
            "status": "offline",
        },
    ]


def test_list_stations_shows_offline_when_station_does_not_answer(stations):
    stations({})

    response = client.get("/stations")

    assert [s["status"] for s in response.json()] == ["offline", "offline", "offline"]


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
    # arm-1 is busy, mbot-1 doesn't answer, vehicle-1 is free
    stations({"http://localhost:8001": "running", "http://localhost:8003": "available"})

    response = client.post("/sessions")

    assert response.status_code == 201
    assert response.json()["station_id"] == "vehicle-1"
    assert response.json()["robot_type"] == "vehicle"


def test_create_session_on_chosen_station(stations):
    stations({"http://localhost:8001": "available", "http://localhost:8003": "available"})

    response = client.post("/sessions", json={"station_id": "vehicle-1"})

    assert response.status_code == 201
    assert response.json()["station_id"] == "vehicle-1"


def test_create_session_on_chosen_station_that_is_not_free(stations):
    stations({"http://localhost:8001": "available", "http://localhost:8003": "running"})

    response = client.post("/sessions", json={"station_id": "vehicle-1"})

    assert response.status_code == 409
    assert "That station isn't free" in response.json()["detail"]


def test_create_session_on_unknown_station(stations):
    stations({"http://localhost:8001": "available"})

    response = client.post("/sessions", json={"station_id": "nope-1"})

    assert response.status_code == 404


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
