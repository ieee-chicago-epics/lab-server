"""Add starter data: one fake user and one mock station.

Run with: python -m app.db.seed
Safe to run more than once.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

FAKE_USER_EMAIL = "student@example.com"
MOCK_STATION_ID = "arm-1"


def seed(db: Session) -> None:
    from app.db.models import Station, User

    if db.scalar(select(User).where(User.email == FAKE_USER_EMAIL)) is None:
        db.add(User(name="Test Student", email=FAKE_USER_EMAIL))
    if db.get(Station, MOCK_STATION_ID) is None:
        db.add(Station(id=MOCK_STATION_ID, robot_type="arm", address="http://localhost:8001"))
    db.commit()


if __name__ == "__main__":
    from app.db.database import SessionLocal

    with SessionLocal() as db:
        seed(db)
    print(f"Seeded user {FAKE_USER_EMAIL} and station {MOCK_STATION_ID}")
