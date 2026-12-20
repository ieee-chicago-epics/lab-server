import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db.models import Run
from app.db.models import Session as LabSession
from app.main import app
from app.stations.client import StationClient, StationUnavailable
from conftest import ARM_1

client = TestClient(app)


@pytest.fixture
def station(stations):
    """A free arm-1 station; returns the fake so tests can see what it was sent."""
    return stations({ARM_1: "available"})


@pytest.fixture
def session_id(station):
    response = client.post("/sessions")
    assert response.status_code == 201
    return response.json()["session_id"]


def submit(session_id: str, code: str):
    return client.post(f"/sessions/{session_id}/runs", json={"code": code})


def test_submit_sends_code_to_station(db, station, session_id):
    response = submit(session_id, "print('hello')")

    assert response.status_code == 201
    run_id = response.json()["run_id"]
    assert station.runs == [{"address": ARM_1, "run_id": run_id, "code": "print('hello')"}]
    run = db.get(Run, run_id)
    assert run.status == "running"
    assert run.code == "print('hello')"


def test_syntax_error_returns_line_and_sends_nothing(db, station, session_id):
    response = submit(session_id, "x = 1\nprint('hi'\n")

    assert response.status_code == 400
    errors = response.json()["errors"]
    assert len(errors) == 1
    assert errors[0]["line"] == 2
    assert errors[0]["message"]
    assert station.runs == []
    assert db.query(Run).count() == 0


def test_disallowed_import_returns_its_line_and_sends_nothing(db, station, session_id):
    response = submit(session_id, "import time\n\nimport os\n")

    assert response.status_code == 400
    errors = response.json()["errors"]
    assert len(errors) == 1
    assert errors[0]["line"] == 3
    assert "'os'" in errors[0]["message"]
    assert station.runs == []
    assert db.query(Run).count() == 0


@pytest.mark.parametrize(
    "code",
    [
        "from lab import arm",
        "import time",
        "import math, random",
        "import lab.arm",
        "from time import sleep",
    ],
)
def test_allowed_imports_are_accepted(station, session_id, code):
    assert submit(session_id, code).status_code == 201


@pytest.mark.parametrize(
    ("code", "name"),
    [
        ("import os", "'os'"),
        ("import os.path", "'os.path'"),
        ("from subprocess import run", "'subprocess'"),
        ("import time, socket", "'socket'"),
        ("from . import secrets", "'.'"),
        ("def f():\n    import sys\n", "'sys'"),  # nested imports count too
        ("import labx", "'labx'"),  # only the module "lab", not names starting with it
    ],
)
def test_disallowed_imports_are_rejected(station, session_id, code, name):
    response = submit(session_id, code)

    assert response.status_code == 400
    assert name in response.json()["errors"][0]["message"]
    assert station.runs == []


def test_every_disallowed_import_is_reported(station, session_id):
    response = submit(session_id, "import os\nimport time\nfrom sys import argv\n")

    assert response.status_code == 400
    assert [error["line"] for error in response.json()["errors"]] == [1, 3]


def test_oversized_code_is_rejected(db, station, session_id):
    response = submit(session_id, "x = 1\n" * 4000)  # 24 KB

    assert response.status_code == 400
    errors = response.json()["errors"]
    assert len(errors) == 1
    assert "too long" in errors[0]["message"]
    assert "20 KB" in errors[0]["message"]
    assert station.runs == []
    assert db.query(Run).count() == 0


def test_code_at_the_size_limit_is_accepted(station, session_id):
    code = "#" * (20 * 1024)

    assert submit(session_id, code).status_code == 201


def test_station_rejects_run(db, station, session_id):
    station.run_reply = (False, "busy")

    response = submit(session_id, "print('hello')")

    assert response.status_code == 409
    assert "busy" in response.json()["detail"]
    assert db.query(Run).one().status == "error"


def test_station_not_answering_on_run(db, station, session_id):
    station.run_reply = None

    response = submit(session_id, "print('hello')")

    assert response.status_code == 503
    assert db.query(Run).one().status == "error"


def test_submit_to_unknown_session(station):
    assert submit("no-such-session", "print('hello')").status_code == 404


def test_submit_after_session_ended(db, station, session_id):
    db.get(LabSession, session_id).ends_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()

    response = submit(session_id, "print('hello')")

    assert response.status_code == 409
    assert station.runs == []


def test_stop_stops_run_on_station(db, station, session_id):
    run_id = submit(session_id, "while True: pass").json()["run_id"]

    response = client.post(f"/runs/{run_id}/stop")

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert station.stops == [{"address": ARM_1, "run_id": run_id}]
    db.expire_all()
    run = db.get(Run, run_id)
    assert run.status == "stopped"
    assert run.ended_at is not None


def test_stop_run_that_is_not_running(station, session_id):
    run_id = submit(session_id, "while True: pass").json()["run_id"]
    client.post(f"/runs/{run_id}/stop")

    response = client.post(f"/runs/{run_id}/stop")

    assert response.status_code == 409
    assert len(station.stops) == 1


def test_stop_when_station_not_answering_keeps_run_running(db, station, session_id):
    run_id = submit(session_id, "while True: pass").json()["run_id"]
    station.stop_reply = None

    response = client.post(f"/runs/{run_id}/stop")

    assert response.status_code == 503
    db.expire_all()
    assert db.get(Run, run_id).status == "running"


def test_stop_unknown_run(station):
    assert client.post("/runs/no-such-run/stop").status_code == 404


# StationClient run/stop against fake HTTP responses


def make_client(handler) -> StationClient:
    return StationClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_station_client_start_run_sends_code_and_limits():
    sent = {}

    def handler(request):
        sent["url"] = str(request.url)
        sent["body"] = json.loads(request.content)
        return httpx.Response(200, json={"accepted": False, "reason": "busy"})

    result = asyncio.run(make_client(handler).start_run("http://station", "r1", "print(1)", 60, 256))

    assert result == (False, "busy")
    assert sent["url"] == "http://station/run"
    assert sent["body"] == {
        "run_id": "r1",
        "code": "print(1)",
        "limits": {"timeout_s": 60, "memory_mb": 256},
    }


def test_station_client_stop_run():
    def handler(request):
        assert json.loads(request.content) == {"run_id": "r1"}
        return httpx.Response(200, json={"ok": True})

    assert asyncio.run(make_client(handler).stop_run("http://station", "r1")) is True


@pytest.mark.parametrize(
    "handler",
    [
        lambda req: httpx.Response(500),
        lambda req: httpx.Response(200, text="not json"),
        lambda req: httpx.Response(200, json=["not", "an", "object"]),
    ],
)
def test_station_client_bad_reply_raises(handler):
    with pytest.raises(StationUnavailable):
        asyncio.run(make_client(handler).stop_run("http://station", "r1"))
