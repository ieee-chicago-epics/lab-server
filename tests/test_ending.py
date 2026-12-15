import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.db.models import Run, Station, User
from app.db.models import Session as LabSession
from app.main import app
from app.realtime.hub import Hub
from app.sessions.ending import end_expired_sessions
from app.stations.events import handle_event
from conftest import ARM_1

client = TestClient(app)


@pytest.fixture
def station(stations):
    return stations({ARM_1: "available"})


@pytest.fixture
def factory(db):
    return sessionmaker(bind=db.get_bind())


def arm_available() -> bool:
    return next(t for t in client.get("/tracks").json() if t["id"] == "arm")["available"]


def arm_1_status() -> str:
    return next(s for s in client.get("/stations").json() if s["id"] == "arm-1")["status"]


def join_arm() -> str:
    response = client.post("/sessions", json={"track_id": "arm"})
    assert response.status_code == 201
    return response.json()["session_id"]


class FakeBrowser:
    def __init__(self):
        self.received: list[dict] = []

    async def send_json(self, data):
        self.received.append(data)


def test_leaving_stops_the_program_and_resets_the_station(db, station):
    session_id = join_arm()
    run_id = client.post(f"/sessions/{session_id}/runs", json={"code": "print(1)"}).json()["run_id"]

    response = client.post(f"/sessions/{session_id}/end")

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    db.expire_all()
    assert db.get(LabSession, session_id).ended_at is not None
    assert db.get(Run, run_id).status == "stopped"
    assert station.stops == [{"address": ARM_1, "run_id": run_id}]
    assert station.resets == [{"address": ARM_1, "kind": "full"}]


def test_the_station_is_not_offered_until_its_reset_is_done(db, factory, station):
    session_id = join_arm()
    client.post(f"/sessions/{session_id}/end")

    assert not arm_available()
    assert arm_1_status() == "resetting"

    asyncio.run(handle_event("arm-1", {"type": "reset_done", "ok": True}, factory, Hub()))

    assert arm_available()
    assert arm_1_status() == "available"


def test_a_failed_reset_needs_attention(db, factory, station):
    client.post(f"/sessions/{join_arm()}/end")

    asyncio.run(handle_event("arm-1", {"type": "reset_done", "ok": False}, factory, Hub()))

    assert not arm_available()
    assert arm_1_status() == "needs_attention"


@pytest.mark.parametrize("reply", [False, None])  # refused, or no answer
def test_a_reset_the_station_does_not_start_needs_attention(db, station, reply):
    station.reset_reply = reply
    session_id = join_arm()

    assert client.post(f"/sessions/{session_id}/end").status_code == 200

    db.expire_all()
    assert db.get(Station, "arm-1").reset_status == "failed"
    assert arm_1_status() == "needs_attention"


def test_leaving_twice_resets_once(db, station):
    session_id = join_arm()

    client.post(f"/sessions/{session_id}/end")
    response = client.post(f"/sessions/{session_id}/end")

    assert response.status_code == 200
    assert len(station.resets) == 1


def test_leaving_an_unknown_session(db, station):
    assert client.post("/sessions/nope/end").status_code == 404


def test_running_code_after_leaving_is_refused(db, station):
    session_id = join_arm()
    client.post(f"/sessions/{session_id}/end")

    response = client.post(f"/sessions/{session_id}/runs", json={"code": "print(1)"})

    assert response.status_code == 409


def make_expired_session(db) -> str:
    user = db.query(User).first()
    session = LabSession(
        user_id=user.id, station_id="arm-1", ends_at=datetime.now(UTC) - timedelta(seconds=1)
    )
    db.add(session)
    db.commit()
    return session.id


def test_a_session_whose_time_is_up_still_holds_its_station_until_ended(db, station):
    make_expired_session(db)

    assert not arm_available()


def test_sessions_end_when_time_runs_out(db, factory, station):
    session_id = make_expired_session(db)
    hub = Hub()
    browser = FakeBrowser()
    hub.connect(session_id, browser)

    asyncio.run(end_expired_sessions(factory, station, hub))

    db.expire_all()
    assert db.get(LabSession, session_id).ended_at is not None
    assert station.resets == [{"address": ARM_1, "kind": "full"}]
    assert browser.received == [{"type": "session_ended", "reason": "time_up"}]


def test_sessions_with_time_left_are_not_ended(db, factory, station):
    session_id = join_arm()

    asyncio.run(end_expired_sessions(factory, station, Hub()))

    db.expire_all()
    assert db.get(LabSession, session_id).ended_at is None
    assert station.resets == []


def test_leaving_tells_the_browser(db, station):
    session_id = join_arm()

    with client.websocket_connect(f"/sessions/{session_id}/stream") as websocket:
        websocket.receive_json()  # timer
        client.post(f"/sessions/{session_id}/end")
        message = websocket.receive_json()

    assert message == {"type": "session_ended", "reason": "left"}
