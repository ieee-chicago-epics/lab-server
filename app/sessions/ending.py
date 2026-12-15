"""Ending sessions: when a student leaves, or when time runs out."""

import asyncio
import logging
from datetime import UTC, datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Session as LabSession
from app.realtime.hub import Hub
from app.stations.client import StationClient, StationUnavailable

logger = logging.getLogger(__name__)

CHECK_EVERY_S = 5.0

# Leaving and the time running out can happen at the same moment; end each session once.
_end_lock = asyncio.Lock()


async def end_session(
    db: Session, session: LabSession, client: StationClient, hub: Hub, reason: str
) -> None:
    """End a session: stop its program, start the station's full reset and tell the browser.

    reason is "left" (the student pressed End session) or "time_up".
    The station stays out of use until it reports a successful reset (see stations/events.py).
    """
    async with _end_lock:
        db.refresh(session)
        if session.ended_at is not None:
            return
        now = datetime.now(UTC)
        session.ended_at = now
        station = session.station
        station.reset_status = "resetting"  # nobody gets this station until the reset is done
        running = [run for run in session.runs if run.status == "running"]
        for run in running:
            run.status = "stopped"
            run.ended_at = now
        db.commit()

    await hub.send(session.id, {"type": "session_ended", "reason": reason})

    for run in running:
        try:
            await client.stop_run(station.address, run.id)
        except StationUnavailable:
            pass  # the full reset stops the program anyway

    try:
        accepted = await client.reset(station.address, "full")
    except StationUnavailable:
        accepted = False
    if not accepted:
        logger.warning("Station %s did not accept the reset; it needs attention", station.id)
        station.reset_status = "failed"
        db.commit()


def expired_sessions(db: Session, now: datetime) -> list[LabSession]:
    """Sessions whose time is up but that haven't been ended yet."""
    rows = db.scalars(select(LabSession).where(LabSession.ended_at.is_(None)))
    return [
        s for s in rows if (s.ends_at if s.ends_at.tzinfo else s.ends_at.replace(tzinfo=UTC)) <= now
    ]


async def end_expired_sessions(
    session_factory: sessionmaker[Session], client: StationClient, hub: Hub
) -> None:
    with session_factory() as db:
        for session in expired_sessions(db, datetime.now(UTC)):
            await end_session(db, session, client, hub, "time_up")


async def end_expired_sessions_forever(session_factory: sessionmaker[Session], hub: Hub) -> None:
    """Background task: every few seconds, end the sessions whose time is up."""
    async with httpx.AsyncClient() as http:
        client = StationClient(http)
        while True:
            try:
                await end_expired_sessions(session_factory, client, hub)
            except Exception:
                logger.exception("Could not end expired sessions")
            await asyncio.sleep(CHECK_EVERY_S)

