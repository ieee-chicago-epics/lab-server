"""Station health, and alerts to a volunteer when a station needs a person.

A station is offline when it stops sending heartbeats (see stations/tracker.py). It needs
attention when its reset failed or it reported a fault; that is saved in the database and
cleared by a person.
"""

import asyncio
import logging

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.db.models import Station
from app.realtime.hub import Hub
from app.stations.events import active_session_ids
from app.stations.tracker import OFFLINE_AFTER_S, StationTracker, get_tracker

logger = logging.getLogger(__name__)

CHECK_EVERY_S = 5.0
WEBHOOK_TIMEOUT_S = 5.0


def needs_attention(station: Station) -> bool:
    return station.reset_status == "failed" or station.fault is not None


def health_of(station: Station, tracker: StationTracker) -> str:
    """One of "needs_attention", "offline" or "ok"."""
    if needs_attention(station):
        return "needs_attention"
    if tracker.is_overdue(station.id):
        return "offline"
    return "ok"


def alert_message(station: Station, health: str, before: str) -> str:
    if health == "offline":
        return f"Station {station.id} is offline: no heartbeat for {OFFLINE_AFTER_S:.0f} seconds."
    if health == "needs_attention":
        if station.fault is not None:
            return f"Station {station.id} needs attention: it reported a fault: {station.fault}"
        return f"Station {station.id} needs attention: its reset failed."
    return f"Station {station.id} has recovered (it was {before.replace('_', ' ')})."


class Alerter:
    """Posts alerts to a Discord or Slack webhook. Without a webhook URL it only logs them."""

    def __init__(self, webhook_url: str | None, http: httpx.AsyncClient) -> None:
        self.webhook_url = webhook_url
        self.http = http

    async def send(self, message: str) -> None:
        logger.warning("Alert: %s", message)
        if not self.webhook_url:
            return
        # Discord webhooks take "content"; Slack webhooks take "text".
        key = "content" if "discord" in self.webhook_url else "text"
        try:
            response = await self.http.post(
                self.webhook_url, json={key: message}, timeout=WEBHOOK_TIMEOUT_S
            )
            response.raise_for_status()
        except httpx.HTTPError as error:
            logger.error("Could not send the alert to the webhook: %s", error)


async def check_stations(
    session_factory: sessionmaker[Session], tracker: StationTracker, hub: Hub, alerter: Alerter
) -> None:
    """Alert when a station's health changes, and tell browsers when their station goes offline."""
    with session_factory() as db:
        stations = list(db.scalars(select(Station)))
        changes = []
        for station in stations:
            health = health_of(station, tracker)
            before = tracker.alerted.get(station.id, "ok")
            if health != before:
                tracker.alerted[station.id] = health
                changes.append(alert_message(station, health, before))

    for message in changes:
        await alerter.send(message)

    for station in stations:
        if tracker.is_overdue(station.id) and hub.station_states.get(station.id) != "offline":
            hub.station_states[station.id] = "offline"
            for session_id in active_session_ids(session_factory, station.id):
                await hub.send(session_id, {"type": "station_status", "status": "offline"})


async def check_stations_forever(session_factory: sessionmaker[Session], hub: Hub) -> None:
    """Background task: every few seconds, check every station's health."""
    async with httpx.AsyncClient() as http:
        alerter = Alerter(settings.alert_webhook_url, http)
        while True:
            try:
                await check_stations(session_factory, get_tracker(), hub, alerter)
            except Exception:
                logger.exception("Could not check station health")
            await asyncio.sleep(CHECK_EVERY_S)
