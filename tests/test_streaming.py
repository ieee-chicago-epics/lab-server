import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.db.models import Run
from app.db.models import Session as LabSession
from app.db.models import User
from app.main import app
from app.realtime.hub import Hub
from app.stations.events import consume_stream, events_url, handle_event, listen_to_station
from conftest import ARM_1

client = TestClient(app)


class FakeBrowser:
    """Stands in for a browser's WebSocket and records what it was sent."""

    def __init__(self):
        self.received: list[dict] = []

    async def send_json(self, data):
        self.received.append(data)


class BrokenBrowser:
    async def send_json(self, data):
        raise RuntimeError("closed")


async def fake_stream(*events):
    """A fake station event stream: yields each event as a JSON message."""
    for event in events:
        yield event if isinstance(event, str) else json.dumps(event)


@pytest.fixture
def factory(db):
    return sessionmaker(bind=db.get_bind())


@pytest.fixture
def hub():
    return Hub()


def make_session_with_run(db, user_id: int, station_id: str = "arm-1") -> tuple[str, str]:
    session = LabSession(
        user_id=user_id, station_id=station_id, ends_at=datetime.now(UTC) + timedelta(minutes=30)
    )
    db.add(session)
    db.commit()
    run = Run(session_id=session.id, code="print('hello')", status="running")
    db.add(run)
    db.commit()
    return session.id, run.id


@pytest.fixture
def user_id(db):
    return db.query(User).first().id


def test_events_url():
    assert events_url("http://localhost:8001") == "ws://localhost:8001/events"
    assert events_url("https://station.lab/") == "wss://station.lab/events"


def test_output_goes_to_the_browser(db, factory, hub, user_id):
    session_id, run_id = make_session_with_run(db, user_id)
    browser = FakeBrowser()
    hub.connect(session_id, browser)
    event = {"type": "output", "run_id": run_id, "stream": "stdout", "text": "hello\n"}

    asyncio.run(consume_stream("arm-1", fake_stream(event), factory, hub))

    assert browser.received == [event]


def test_run_ended_updates_the_run_and_reaches_the_browser(db, factory, hub, user_id):
    session_id, run_id = make_session_with_run(db, user_id)
    browser = FakeBrowser()
    hub.connect(session_id, browser)
    event = {"type": "run_ended", "run_id": run_id, "reason": "finished", "exit_code": 0}

    asyncio.run(consume_stream("arm-1", fake_stream(event), factory, hub))

    db.expire_all()
    run = db.get(Run, run_id)
    assert run.status == "finished"
    assert run.ended_at is not None
    assert browser.received == [event]


@pytest.mark.parametrize("reason", ["stopped", "error", "timeout"])
def test_run_ended_saves_every_reason(db, factory, hub, user_id, reason):
    _, run_id = make_session_with_run(db, user_id)
    event = {"type": "run_ended", "run_id": run_id, "reason": reason, "exit_code": 1}

    asyncio.run(handle_event("arm-1", event, factory, hub))

    db.expire_all()
    assert db.get(Run, run_id).status == reason


def test_unknown_end_reason_is_saved_as_error(db, factory, hub, user_id):
    _, run_id = make_session_with_run(db, user_id)
    event = {"type": "run_ended", "run_id": run_id, "reason": "exploded", "exit_code": 1}

    asyncio.run(handle_event("arm-1", event, factory, hub))

    db.expire_all()
    assert db.get(Run, run_id).status == "error"


def test_run_ended_does_not_overwrite_a_stopped_run(db, factory, hub, user_id):
    _, run_id = make_session_with_run(db, user_id)
    run = db.get(Run, run_id)
    run.status = "stopped"
    db.commit()
    event = {"type": "run_ended", "run_id": run_id, "reason": "finished", "exit_code": 0}

    asyncio.run(handle_event("arm-1", event, factory, hub))

    db.expire_all()
    assert db.get(Run, run_id).status == "stopped"


def test_only_the_owning_session_gets_the_events(db, factory, hub, user_id):
    mine, my_run = make_session_with_run(db, user_id)
    theirs, _ = make_session_with_run(db, user_id, station_id="arm-2")
    my_browser, their_browser = FakeBrowser(), FakeBrowser()
    hub.connect(mine, my_browser)
    hub.connect(theirs, their_browser)
    event = {"type": "output", "run_id": my_run, "stream": "stdout", "text": "secret\n"}

    asyncio.run(handle_event("arm-1", event, factory, hub))

    assert my_browser.received == [event]
    assert their_browser.received == []


def test_events_for_unknown_runs_are_ignored(db, factory, hub, user_id):
    session_id, _ = make_session_with_run(db, user_id)
    browser = FakeBrowser()
    hub.connect(session_id, browser)
    event = {"type": "output", "run_id": "nope", "stream": "stdout", "text": "x"}

    asyncio.run(handle_event("arm-1", event, factory, hub))

    assert browser.received == []


def test_bad_messages_do_not_stop_the_stream(db, factory, hub, user_id):
    session_id, run_id = make_session_with_run(db, user_id)
    browser = FakeBrowser()
    hub.connect(session_id, browser)
    good = {"type": "output", "run_id": run_id, "stream": "stdout", "text": "ok\n"}

    asyncio.run(consume_stream("arm-1", fake_stream("not json", "[1, 2]", {"type": "output"}, good), factory, hub))

    assert browser.received == [good]


def test_heartbeat_sends_station_status_when_it_changes(db, factory, hub, user_id):
    mine, _ = make_session_with_run(db, user_id)
    elsewhere, _ = make_session_with_run(db, user_id, station_id="arm-2")
    my_browser, other_browser = FakeBrowser(), FakeBrowser()
    hub.connect(mine, my_browser)
    hub.connect(elsewhere, other_browser)
    beat = {"type": "heartbeat", "state": "running", "time": "2026-11-10T15:00:00Z"}

    asyncio.run(consume_stream("arm-1", fake_stream(beat, beat), factory, hub))

    assert my_browser.received == [{"type": "station_status", "status": "running"}]  # not repeated
    assert other_browser.received == []


def test_a_closed_browser_is_dropped_and_the_others_still_get_events(hub):
    good = FakeBrowser()
    hub.connect("s1", BrokenBrowser())
    hub.connect("s1", good)

    asyncio.run(hub.send("s1", {"type": "timer"}))
    asyncio.run(hub.send("s1", {"type": "timer"}))

    assert good.received == [{"type": "timer"}, {"type": "timer"}]


def test_listener_reconnects_after_the_station_drops(db, factory, hub, user_id):
    session_id, run_id = make_session_with_run(db, user_id)
    browser = FakeBrowser()
    hub.connect(session_id, browser)
    event = {"type": "output", "run_id": run_id, "stream": "stdout", "text": "hi\n"}
    attempts = []

    @asynccontextmanager
    async def connect(url):
        attempts.append(url)
        if len(attempts) == 1:
            raise ConnectionRefusedError  # the station isn't up yet
        yield fake_stream(event)

    async def run():
        task = asyncio.create_task(
            listen_to_station("arm-1", ARM_1, factory, hub, connect=connect, first_delay_s=0.01)
        )
        await asyncio.sleep(0.2)
        task.cancel()

    asyncio.run(run())

    assert attempts[:2] == ["ws://localhost:8001/events"] * 2
    assert browser.received[0] == event


def test_stream_sends_the_timer_first(db, station, user_id):
    session_id = client.post("/sessions").json()["session_id"]

    with client.websocket_connect(f"/sessions/{session_id}/stream") as websocket:
        message = websocket.receive_json()

    assert message["type"] == "timer"
    assert message["ends_at"]


def test_stream_rejects_an_unknown_session(db):
    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect("/sessions/nope/stream") as websocket:
            websocket.receive_json()

    assert error.value.code == 4404


def test_submitting_a_run_sends_run_started_to_the_browser(db, station):
    session_id = client.post("/sessions").json()["session_id"]

    with client.websocket_connect(f"/sessions/{session_id}/stream") as websocket:
        websocket.receive_json()  # timer
        run_id = client.post(f"/sessions/{session_id}/runs", json={"code": "print('hello')"}).json()["run_id"]
        message = websocket.receive_json()

    assert message == {"type": "run_started", "run_id": run_id}


@pytest.fixture
def station(stations):
    return stations({ARM_1: "available"})
