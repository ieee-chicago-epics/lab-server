from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import Session

from app.db.models import Station, Track, User
from app.db.seed import seed

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def db_url(tmp_path):
    return f"sqlite:///{tmp_path / 'test.db'}"


def alembic_config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def test_migration_creates_all_tables(db_url):
    command.upgrade(alembic_config(db_url), "head")

    tables = set(inspect(create_engine(db_url)).get_table_names())
    assert {"tracks", "users", "stations", "sessions", "runs"} <= tables


def test_migration_adds_the_three_tracks_in_order(db_url):
    command.upgrade(alembic_config(db_url), "head")

    with Session(create_engine(db_url)) as db:
        tracks = [(t.id, t.name, t.level) for t in db.scalars(select(Track).order_by(Track.position))]
    assert tracks == [
        ("mbot", "Maze Robot", "Entry"),
        ("arm", "Robotic Arm", "Intermediate"),
        ("vehicle", "Self-Driving Vehicle", "Advanced"),
    ]


def test_migration_matches_models(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.check(config)  # fails if a model changed without a new migration


def test_migration_downgrades_cleanly(db_url):
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    tables = set(inspect(create_engine(db_url)).get_table_names())
    assert tables <= {"alembic_version"}


def test_seed_adds_fake_user_and_one_station_per_track_once(db_url):
    command.upgrade(alembic_config(db_url), "head")

    with Session(create_engine(db_url)) as db:
        seed(db)
        seed(db)  # running twice must not duplicate anything

        assert db.scalar(select(func.count()).select_from(User)) == 1
        stations = {s.id: (s.robot_type, s.address) for s in db.scalars(select(Station))}
        assert stations == {
            "arm-1": ("arm", "http://localhost:8001"),
            "mbot-1": ("mbot", "http://localhost:8002"),
            "vehicle-1": ("vehicle", "http://localhost:8003"),
        }
        assert db.get(Station, "mbot-1").track.name == "Maze Robot"
