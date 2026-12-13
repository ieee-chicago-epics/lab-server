from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import Session

from app.db.models import Station, User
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
    assert {"users", "stations", "sessions", "runs"} <= tables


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


def test_seed_adds_fake_user_and_mock_station_once(db_url):
    command.upgrade(alembic_config(db_url), "head")

    with Session(create_engine(db_url)) as db:
        seed(db)
        seed(db)  # running twice must not duplicate anything

        assert db.scalar(select(func.count()).select_from(User)) == 1
        station = db.get(Station, "arm-1")
        assert station is not None
        assert station.robot_type == "arm"
        assert station.address == "http://localhost:8001"
