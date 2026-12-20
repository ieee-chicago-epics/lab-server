import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    sessions: Mapped[list["Session"]] = relationship(back_populates="user")


class Track(Base):
    """A kind of robot students can learn with, e.g. "Robotic Arm"."""

    __tablename__ = "tracks"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)  # e.g. "arm"
    name: Mapped[str] = mapped_column(String(100))  # shown to students
    level: Mapped[str] = mapped_column(String(50))  # e.g. "Entry"
    position: Mapped[int]  # display order, easiest first

    stations: Mapped[list["Station"]] = relationship(back_populates="track")


class Station(Base):
    __tablename__ = "stations"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)  # e.g. "arm-1"
    robot_type: Mapped[str] = mapped_column(
        ForeignKey("tracks.id", name="fk_stations_robot_type_tracks")
    )
    address: Mapped[str] = mapped_column(String(200))  # e.g. "http://localhost:8001"
    # Set while the station is being reset after a session: "resetting", or "failed" if the
    # reset didn't succeed. The station isn't offered to students until it is cleared.
    reset_status: Mapped[str | None] = mapped_column(String(20))
    # The message of the last fault the station reported. The station isn't offered to students
    # while it is set; a person clears it after fixing the station.
    fault: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    track: Mapped[Track] = relationship(back_populates="stations")
    sessions: Mapped[list["Session"]] = relationship(back_populates="station")


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    station_id: Mapped[str] = mapped_column(ForeignKey("stations.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="sessions")
    station: Mapped[Station] = relationship(back_populates="sessions")
    runs: Mapped[list["Run"]] = relationship(back_populates="session")


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'finished', 'stopped', 'error', 'timeout')",
            name="ck_runs_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    code: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    session: Mapped[Session] = relationship(back_populates="runs")
