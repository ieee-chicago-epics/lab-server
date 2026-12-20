import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.db.models import Session as LabSession
from app.main import app
from app.realtime.hub import Hub
from app.stations.events import handle_event
from conftest import ARM_1

client = TestClient(app)


@pytest.fixture
def station(stations):
    """A free arm-1 station; returns the fake so tests can see what it was sent."""
    return stations({ARM_1: "available"})


@pytest.fixture
def session_id(station):
    response = client.post("/sessions", json={"track_id": "arm"})
    assert response.status_code == 201
    return response.json()["session_id"]


@pytest.fixture
def factory(db):
    return sessionmaker(bind=db.get_bind())


class FakeBrowser:
    def __init__(self):
        self.received: list[dict] = []

    async def send_json(self, data):
        self.received.append(data)


def reset_robot(session_id: str):
    return client.post(f"/sessions/{session_id}/reset-robot")


def test_reset_sends_the_robot_home(station, session_id):
    response = reset_robot(session_id)

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert station.resets == [{"address": ARM_1, "kind": "home"}]


def test_reset_is_refused_while_a_program_runs(station, session_id):
    run_id = client.post(f"/sessions/{session_id}/runs", json={"code": "print(1)"}).json()["run_id"]

    response = reset_robot(session_id)

    assert response.status_code == 409
    assert "Stop it" in response.json()["detail"]
    assert station.resets == []

    # Once the program is stopped, the reset works.
    client.post(f"/runs/{run_id}/stop")
    assert reset_robot(session_id).status_code == 200


def test_reset_is_refused_after_leaving(station, session_id):
    client.post(f"/sessions/{session_id}/end")
    station.resets.clear()  # leaving starts a full reset; only look at what comes after

    response = reset_robot(session_id)

    assert response.status_code == 409
    assert response.json()["detail"] == "This session has ended."
    assert station.resets == []


def test_reset_is_refused_when_time_is_up(db, station, session_id):
    session = db.get(LabSession, session_id)
    session.ends_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()

    response = reset_robot(session_id)

    assert response.status_code == 409
    assert station.resets == []


def test_reset_unknown_session(station):
    assert reset_robot("no-such-session").status_code == 404


def test_reset_when_the_station_refuses(station, session_id):
    station.reset_reply = False

    assert reset_robot(session_id).status_code == 409


def test_reset_when_the_station_does_not_answer(station, session_id):
    station.reset_reply = None

    assert reset_robot(session_id).status_code == 503


def test_reset_progress_reaches_the_browser(factory, station, session_id):
    hub = Hub()
    browser = FakeBrowser()
    hub.connect(session_id, browser)
    progress = {"type": "reset_progress", "step": "robot", "status": "ok"}

    asyncio.run(handle_event("arm-1", progress, factory, hub))

    assert browser.received == [progress]


def test_reset_progress_does_not_reach_other_stations_or_ended_sessions(factory, station, session_id):
    hub = Hub()
    browser = FakeBrowser()
    hub.connect(session_id, browser)
    progress = {"type": "reset_progress", "step": "robot", "status": "ok"}

    asyncio.run(handle_event("arm-2", progress, factory, hub))  # another station
    client.post(f"/sessions/{session_id}/end")
    asyncio.run(handle_event("arm-1", progress, factory, hub))  # the end-of-session full reset

    assert browser.received == []
