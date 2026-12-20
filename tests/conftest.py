import os

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://test:test@localhost:5432/test")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db.database import get_db  # noqa: E402
from app.db.models import Station  # noqa: E402
from app.db.seed import seed  # noqa: E402
from app.main import app  # noqa: E402
from app.stations import tracker as tracker_module  # noqa: E402
from app.stations.client import StationUnavailable, get_station_client  # noqa: E402
from app.stations.tracker import StationTracker  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ARM_1 = "http://localhost:8001"  # address of the seeded mock station


class FakeStationClient:
    """Pretends to be the stations, and records what the backend asked them."""

    def __init__(self, states: dict[str, str]) -> None:
        self.states = states  # address -> state; unknown addresses are offline
        self.run_reply: tuple[bool, str | None] | None = (True, None)  # None = no answer
        self.stop_reply: bool | None = True  # None = no answer
        self.reset_reply: bool | None = True  # None = no answer
        self.runs: list[dict] = []
        self.stops: list[dict] = []
        self.resets: list[dict] = []

    async def get_state(self, address: str) -> str:
        return self.states.get(address, "offline")

    async def start_run(self, address, run_id, code, timeout_s, memory_mb):
        self.runs.append({"address": address, "run_id": run_id, "code": code})
        if self.run_reply is None:
            raise StationUnavailable("no answer")
        return self.run_reply

    async def stop_run(self, address, run_id):
        self.stops.append({"address": address, "run_id": run_id})
        if self.stop_reply is None:
            raise StationUnavailable("no answer")
        return self.stop_reply

    async def reset(self, address, kind):
        self.resets.append({"address": address, "kind": kind})
        if self.reset_reply is None:
            raise StationUnavailable("no answer")
        return self.reset_reply


@pytest.fixture
def db(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")  # same tables and tracks as the real database
    engine = create_engine(url)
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


class FakeClock:
    """A clock tests can move forward."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture(autouse=True)
def tracker(monkeypatch, clock):
    """A fresh station tracker for every test, on a clock the test controls."""
    fresh = StationTracker(clock)
    monkeypatch.setattr(tracker_module, "tracker", fresh)
    return fresh


@pytest.fixture
def stations(db, tracker):
    """Set what each station answers, as if each had just sent a heartbeat with that state.
    Returns the fake so tests can check what was sent."""

    def set_states(states: dict[str, str]) -> FakeStationClient:
        fake = FakeStationClient(states)
        app.dependency_overrides[get_station_client] = lambda: fake
        for station in db.query(Station):
            if station.address in states:
                tracker.heartbeat(station.id, states[station.address])
        return fake

    return set_states
