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


# Seeded addresses: arm-1 8001, mbot-1 8002, vehicle-1 8003, mbot-2..5 8004-8007,
# arm-2 8008, vehicle-2 8009, vehicle-3 8010. Addresses not given to the fake are offline.
ARM_1 = "http://localhost:8001"
ARM_2 = "http://localhost:8008"
VEHICLE_1 = "http://localhost:8003"


def test_list_stations_in_track_order(stations):
    stations({ARM_1: "available"})

    response = client.get("/stations")

    assert response.status_code == 200
    body = response.json()
    assert [s["id"] for s in body] == [
        "mbot-1", "mbot-2", "mbot-3", "mbot-4", "mbot-5",
        "arm-1", "arm-2",
        "vehicle-1", "vehicle-2", "vehicle-3",
    ]  # fmt: skip
    arm_1 = body[5]
    assert arm_1 == {
        "id": "arm-1",
        "robot_type": "arm",
        "track_name": "Robotic Arm",
        "level": "Intermediate",
        "status": "available",
    }
    assert body[0]["status"] == "offline"


def test_list_tracks_in_order_with_availability(stations):
    stations({ARM_2: "available", VEHICLE_1: "running"})

    response = client.get("/tracks")

    assert response.status_code == 200
    assert response.json() == [
        {"id": "mbot", "name": "Maze Robot", "level": "Entry", "available": False},
        {"id": "arm", "name": "Robotic Arm", "level": "Intermediate", "available": True},
        {"id": "vehicle", "name": "Self-Driving Vehicle", "level": "Advanced", "available": False},
    ]


def test_track_not_available_when_its_only_free_robot_is_held(stations):
    stations({ARM_1: "available"})
    client.post("/sessions", json={"track_id": "arm"})

    tracks = {t["id"]: t["available"] for t in client.get("/tracks").json()}

    assert tracks["arm"] is False


def test_track_still_available_while_another_unit_is_free(stations):
    stations({ARM_1: "available", ARM_2: "available"})
    client.post("/sessions", json={"track_id": "arm"})

    tracks = {t["id"]: t["available"] for t in client.get("/tracks").json()}

    assert tracks["arm"] is True


def test_create_session_on_free_station(db, stations):
    stations({ARM_1: "available"})

    response = client.post("/sessions")

    assert response.status_code == 201
    body = response.json()
    assert body["station_id"] == "arm-1"
    assert body["robot_type"] == "arm"
    assert body["video_url"]
    ends_at = datetime.fromisoformat(body["ends_at"])
    assert timedelta(minutes=29) < ends_at - datetime.now(UTC) <= timedelta(minutes=30)
    assert db.get(LabSession, body["session_id"]) is not None


def test_create_session_skips_busy_and_offline_stations(stations):
    # arm-1 is busy, every mBot is offline, vehicle-1 is free
    stations({ARM_1: "running", VEHICLE_1: "available"})

    response = client.post("/sessions")

    assert response.status_code == 201
    assert response.json()["station_id"] == "vehicle-1"


def test_list_stations_shows_in_use_when_a_student_holds_it(stations):
    stations({ARM_1: "available"})
    client.post("/sessions", json={"track_id": "arm"})

    response = client.get("/stations")

    arm = next(s for s in response.json() if s["id"] == "arm-1")
    assert arm["status"] == "in_use"


def test_create_session_on_chosen_track_picks_a_free_unit(stations):
    stations({ARM_1: "running", ARM_2: "available", VEHICLE_1: "available"})

    response = client.post("/sessions", json={"track_id": "arm"})

    assert response.status_code == 201
    assert response.json()["station_id"] == "arm-2"
    assert response.json()["robot_type"] == "arm"
    assert response.json()["track_name"] == "Robotic Arm"


def test_create_session_on_track_with_no_free_unit(stations):
    stations({ARM_1: "available", VEHICLE_1: "running"})

    response = client.post("/sessions", json={"track_id": "vehicle"})

    assert response.status_code == 409
    assert "No Self-Driving Vehicle is free" in response.json()["detail"]


def test_create_session_on_unknown_track(stations):
    stations({ARM_1: "available"})

    response = client.post("/sessions", json={"track_id": "nope"})

    assert response.status_code == 404


def test_create_session_fails_when_no_station_is_free(stations):
    stations({ARM_1: "running"})

    response = client.post("/sessions")

    assert response.status_code == 409
    assert "No station is free" in response.json()["detail"]


def test_station_with_active_session_is_not_given_out_twice(db, stations):
    stations({ARM_1: "available"})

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
