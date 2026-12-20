"""Listens to each station's event stream (WS /events) and passes events on to browsers."""

import asyncio
import json
import logging
from collections.abc import AsyncIterable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any

import websockets
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Run
from app.db.models import Session as LabSession
from app.db.models import Station
from app.realtime.hub import Hub
from app.stations.tracker import get_tracker

logger = logging.getLogger(__name__)

RUN_END_REASONS = {"finished", "stopped", "error", "timeout"}
FIRST_RECONNECT_DELAY_S = 1.0
MAX_RECONNECT_DELAY_S = 10.0

# Opens a station's event stream. Tests replace this with a fake.
Connect = Callable[[str], AbstractAsyncContextManager[AsyncIterable[str | bytes]]]


def events_url(address: str) -> str:
    """http://host:8001 -> ws://host:8001/events"""
    return address.replace("http://", "ws://", 1).replace("https://", "wss://", 1).rstrip("/") + "/events"


async def handle_event(
    station_id: str, event: dict[str, Any], session_factory: sessionmaker[Session], hub: Hub
) -> None:
    """Act on one event from a station."""
    kind = event.get("type")

    if kind == "heartbeat":
        state = event.get("state")
        if not isinstance(state, str):
            return
        get_tracker().heartbeat(station_id, state)
        if hub.station_states.get(station_id) != state:
            hub.station_states[station_id] = state
            for session_id in active_session_ids(session_factory, station_id):
                await hub.send(session_id, {"type": "station_status", "status": state})

    elif kind == "reset_progress":
        # Progress of a reset. Only a session still in progress (the Reset robot button) sees it.
        for session_id in active_session_ids(session_factory, station_id):
            await hub.send(session_id, event)

    elif kind == "reset_done":
        # The end-of-session reset finished: free the station, or leave it for a person.
        with session_factory() as db:
            station = db.get(Station, station_id)
            if station is not None and station.reset_status == "resetting":
                station.reset_status = None if event.get("ok") is True else "failed"
                db.commit()
                if station.reset_status == "failed":
                    logger.warning("Station %s failed its reset; it needs attention", station_id)

    elif kind == "fault":
        # Something is wrong with the station: keep it out of use until a person fixes it.
        message = event.get("message")
        with session_factory() as db:
            station = db.get(Station, station_id)
            if station is not None:
                station.fault = message if isinstance(message, str) and message else "unknown fault"
                db.commit()
        logger.warning("Station %s reported a fault: %r", station_id, message)

    elif kind in ("output", "run_ended"):
        run_id = event.get("run_id")
        if not isinstance(run_id, str):
            return
        with session_factory() as db:
            run = db.get(Run, run_id)
            if run is None:
                logger.warning("Station %s sent %s for unknown run %s", station_id, kind, run_id)
                return
            session_id = run.session_id  # only this session gets the run's events
            if kind == "run_ended":
                reason = event.get("reason")
                if run.status == "running":
                    run.status = reason if reason in RUN_END_REASONS else "error"
                    run.ended_at = datetime.now(UTC)
                    db.commit()
        await hub.send(session_id, event)


def active_session_ids(session_factory: sessionmaker[Session], station_id: str) -> list[str]:
    with session_factory() as db:
        rows = db.scalars(
            select(LabSession).where(
                LabSession.station_id == station_id, LabSession.ended_at.is_(None)
            )
        )
        now = datetime.now(UTC)
        ids = []
        for row in rows:
            ends_at = row.ends_at if row.ends_at.tzinfo else row.ends_at.replace(tzinfo=UTC)
            if ends_at > now:
                ids.append(row.id)
        return ids


async def consume_stream(
    station_id: str,
    messages: AsyncIterable[str | bytes],
    session_factory: sessionmaker[Session],
    hub: Hub,
) -> None:
    """Handle every message on one open connection until it closes."""
    async for message in messages:
        try:
            event = json.loads(message)
        except ValueError:
            logger.warning("Station %s sent something that isn't JSON", station_id)
            continue
        if not isinstance(event, dict):
            continue
        try:
            await handle_event(station_id, event, session_factory, hub)
        except Exception:  # one bad event must not stop the stream
            logger.exception("Could not handle %r event from station %s", event.get("type"), station_id)


async def listen_to_station(
    station_id: str,
    address: str,
    session_factory: sessionmaker[Session],
    hub: Hub,
    connect: Connect = websockets.connect,
    first_delay_s: float = FIRST_RECONNECT_DELAY_S,
) -> None:
    """Keep a connection to one station open, reconnecting (with a growing pause) if it drops."""
    url = events_url(address)
    delay = first_delay_s
    while True:
        try:
            async with connect(url) as messages:
                logger.info("Connected to the events of station %s", station_id)
                delay = first_delay_s
                await consume_stream(station_id, messages, session_factory, hub)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.debug("Events of station %s unavailable: %s", station_id, error)
        await asyncio.sleep(delay)
        delay = min(delay * 2, MAX_RECONNECT_DELAY_S)


def start_listeners(session_factory: sessionmaker[Session], hub: Hub) -> list[asyncio.Task]:
    """Start one listener per station in the database."""
    try:
        with session_factory() as db:
            # Only the columns needed here, so a newer model doesn't break startup before migrating.
            stations = list(db.execute(select(Station.id, Station.address)).tuples())
    except SQLAlchemyError:
        logger.error(
            "Could not read the stations. Run `alembic upgrade head`, then restart the backend."
        )
        return []
    return [
        asyncio.create_task(listen_to_station(station_id, address, session_factory, hub))
        for station_id, address in stations
    ]
