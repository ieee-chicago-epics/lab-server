"""Add starter data: one fake user and the mock stations.

The tracks themselves are added by the migrations.
Run with: python -m app.db.seed
Safe to run more than once.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

FAKE_USER_EMAIL = "student@example.com"

# Mock stations, matching the units in lab-docs (budget): 5 mBot2, 2 arms, 3 vehicles.
# Each mock station runs on its own port.
MOCK_STATIONS = [
    {"id": "arm-1", "robot_type": "arm", "address": "http://localhost:8001"},
    {"id": "mbot-1", "robot_type": "mbot", "address": "http://localhost:8002"},
    {"id": "vehicle-1", "robot_type": "vehicle", "address": "http://localhost:8003"},
    {"id": "mbot-2", "robot_type": "mbot", "address": "http://localhost:8004"},
    {"id": "mbot-3", "robot_type": "mbot", "address": "http://localhost:8005"},
    {"id": "mbot-4", "robot_type": "mbot", "address": "http://localhost:8006"},
    {"id": "mbot-5", "robot_type": "mbot", "address": "http://localhost:8007"},
    {"id": "arm-2", "robot_type": "arm", "address": "http://localhost:8008"},
    {"id": "vehicle-2", "robot_type": "vehicle", "address": "http://localhost:8009"},
    {"id": "vehicle-3", "robot_type": "vehicle", "address": "http://localhost:8010"},
]


def seed(db: Session) -> None:
    from app.db.models import Station, User

    if db.scalar(select(User).where(User.email == FAKE_USER_EMAIL)) is None:
        db.add(User(name="Test Student", email=FAKE_USER_EMAIL))
    for station in MOCK_STATIONS:
        if db.get(Station, station["id"]) is None:
            db.add(Station(**station))
    db.commit()


if __name__ == "__main__":
    from app.db.database import SessionLocal

    with SessionLocal() as db:
        seed(db)
    ids = ", ".join(s["id"] for s in MOCK_STATIONS)
    print(f"Seeded user {FAKE_USER_EMAIL} and stations {ids}")
