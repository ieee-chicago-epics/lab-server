import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.db.models import Session as LabSession
from app.db.models import Station, User
from app.main import app
from app.realtime.hub import Hub
from app.stations.events import handle_event
from app.stations.health import Alerter, check_stations
from app.stations.tracker import OFFLINE_AFTER_S

client = TestClient(app)

ALL_STATIONS = [
    "mbot-1", "mbot-2", "mbot-3", "mbot-4", "mbot-5",
    "arm-1", "arm-2",
    "vehicle-1", "vehicle-2", "vehicle-3",
]  # fmt: skip


class FakeWebhook:
    """Records what was posted to the webhook."""

    def __init__(self, status: int = 204):
        self.status = status
        self.posts: list[dict] = []

    def alerter(self, url: str | None = "https://hooks.slack.com/services/test") -> Alerter:
        def handle(request: httpx.Request) -> httpx.Response:
            self.posts.append({"url": str(request.url), "body": json.loads(request.content)})
            return httpx.Response(self.status)

        return Alerter(url, httpx.AsyncClient(transport=httpx.MockTransport(handle)))

    def texts(self) -> list[str]:
        return [post["body"].get("text") or post["body"].get("content") for post in self.posts]


class FakeBrowser:
    def __init__(self):
        self.received: list[dict] = []

    async def send_json(self, data):
        self.received.append(data)


@pytest.fixture
def factory(db):
    return sessionmaker(bind=db.get_bind())


@pytest.fixture
def hub():
    return Hub()


@pytest.fixture
def webhook():
    return FakeWebhook()


@pytest.fixture
def health_logs(monkeypatch, caplog):
    """Captured log text. Running the migrations (alembic's fileConfig) turns off existing
    loggers, so turn this one back on."""
    monkeypatch.setattr(logging.getLogger("app.stations.health"), "disabled", False)
    return caplog


def beat(factory, hub, station_id: str, state: str = "available") -> None:
    asyncio.run(handle_event(station_id, {"type": "heartbeat", "state": state}, factory, hub))


def beat_all(factory, hub, state: str = "available") -> None:
    for station_id in ALL_STATIONS:
        beat(factory, hub, station_id, state)


def check(factory, tracker, hub, webhook) -> None:
    asyncio.run(check_stations(factory, tracker, hub, webhook.alerter()))


def arm_1_status() -> str:
    return next(s for s in client.get("/stations").json() if s["id"] == "arm-1")["status"]


def arm_available() -> bool:
    return next(t for t in client.get("/tracks").json() if t["id"] == "arm")["available"]


# State from heartbeats


def test_stations_use_the_state_from_heartbeats(db, factory, hub):
    beat(factory, hub, "arm-1", "running")

    assert arm_1_status() == "running"


def test_a_station_never_heard_from_is_offline(db):
    assert arm_1_status() == "offline"
    assert not arm_available()


def test_a_station_that_stops_sending_heartbeats_is_offline(db, factory, hub, clock):
    beat(factory, hub, "arm-1")
    assert arm_1_status() == "available"
    assert arm_available()

    clock.now += OFFLINE_AFTER_S + 1

    assert arm_1_status() == "offline"
    assert not arm_available()
    assert client.post("/sessions", json={"track_id": "arm"}).status_code == 409


def test_a_station_is_back_when_heartbeats_return(db, factory, hub, clock):
    beat(factory, hub, "arm-1")
    clock.now += OFFLINE_AFTER_S + 1
    beat(factory, hub, "arm-1")

    assert arm_1_status() == "available"


# Needs attention


def test_a_fault_needs_attention_and_the_station_is_not_assigned(db, factory, hub):
    beat(factory, hub, "arm-1")
    beat(factory, hub, "arm-2", "running")

    fault = {"type": "fault", "message": "gripper jammed"}
    asyncio.run(handle_event("arm-1", fault, factory, hub))

    db.expire_all()
    assert db.get(Station, "arm-1").fault == "gripper jammed"
    assert arm_1_status() == "needs_attention"
    assert not arm_available()
    assert client.post("/sessions", json={"track_id": "arm"}).status_code == 409


def test_a_failed_reset_needs_attention_and_the_station_is_not_assigned(db, factory, hub):
    beat(factory, hub, "arm-1")
    beat(factory, hub, "arm-2", "running")
    db.get(Station, "arm-1").reset_status = "resetting"
    db.commit()

    asyncio.run(handle_event("arm-1", {"type": "reset_done", "ok": False}, factory, hub))

    assert arm_1_status() == "needs_attention"
    assert not arm_available()
    assert client.post("/sessions", json={"track_id": "arm"}).status_code == 409


def test_a_fault_without_a_message_still_counts(db, factory, hub):
    asyncio.run(handle_event("arm-1", {"type": "fault"}, factory, hub))

    db.expire_all()
    assert db.get(Station, "arm-1").fault == "unknown fault"


# Alerts


def test_no_alert_while_all_stations_are_healthy(db, factory, tracker, hub, webhook):
    beat_all(factory, hub)

    check(factory, tracker, hub, webhook)

    assert webhook.posts == []


def test_no_offline_alert_right_after_startup(db, factory, tracker, hub, webhook):
    # Nothing heard yet, but give the stations time to connect before calling them offline.
    check(factory, tracker, hub, webhook)

    assert webhook.posts == []


def test_a_station_that_never_connects_is_alerted_after_the_wait(db, factory, tracker, hub, webhook, clock):
    clock.now += OFFLINE_AFTER_S + 1

    check(factory, tracker, hub, webhook)

    assert len(webhook.posts) == len(ALL_STATIONS)


def test_an_alert_is_sent_when_a_station_goes_offline_and_recovers(
    db, factory, tracker, hub, webhook, clock
):
    beat_all(factory, hub)
    clock.now += OFFLINE_AFTER_S + 1
    for station_id in ALL_STATIONS:
        if station_id != "arm-1":
            beat(factory, hub, station_id)

    check(factory, tracker, hub, webhook)
    check(factory, tracker, hub, webhook)  # still offline: no second alert

    assert webhook.texts() == ["Station arm-1 is offline: no heartbeat for 15 seconds."]

    beat(factory, hub, "arm-1")
    check(factory, tracker, hub, webhook)

    assert webhook.texts()[1] == "Station arm-1 has recovered (it was offline)."


def test_an_alert_is_sent_when_a_reset_fails(db, factory, tracker, hub, webhook):
    beat_all(factory, hub)
    db.get(Station, "arm-1").reset_status = "resetting"
    db.commit()

    asyncio.run(handle_event("arm-1", {"type": "reset_done", "ok": False}, factory, hub))
    check(factory, tracker, hub, webhook)

    assert webhook.texts() == ["Station arm-1 needs attention: its reset failed."]


def test_an_alert_is_sent_for_a_fault_and_when_it_is_cleared(db, factory, tracker, hub, webhook):
    beat_all(factory, hub)
    asyncio.run(handle_event("arm-1", {"type": "fault", "message": "motor hot"}, factory, hub))

    check(factory, tracker, hub, webhook)

    assert webhook.texts() == ["Station arm-1 needs attention: it reported a fault: motor hot"]

    # A person fixes the station and clears the fault.
    db.expire_all()
    db.get(Station, "arm-1").fault = None
    db.commit()
    check(factory, tracker, hub, webhook)

    assert webhook.texts()[1] == "Station arm-1 has recovered (it was needs attention)."


def test_the_browser_is_told_when_its_station_goes_offline(db, factory, tracker, hub, webhook, clock):
    user = db.query(User).first()
    session = LabSession(
        user_id=user.id, station_id="arm-1", ends_at=datetime.now(UTC) + timedelta(minutes=30)
    )
    db.add(session)
    db.commit()
    browser = FakeBrowser()
    hub.connect(session.id, browser)
    beat(factory, hub, "arm-1", "running")
    clock.now += OFFLINE_AFTER_S + 1

    check(factory, tracker, hub, webhook)
    check(factory, tracker, hub, webhook)

    assert browser.received == [
        {"type": "station_status", "status": "running"},
        {"type": "station_status", "status": "offline"},  # once
    ]


# The webhook


def test_slack_webhooks_get_text(webhook):
    asyncio.run(webhook.alerter("https://hooks.slack.com/services/x").send("hello"))

    assert webhook.posts == [{"url": "https://hooks.slack.com/services/x", "body": {"text": "hello"}}]


def test_discord_webhooks_get_content(webhook):
    asyncio.run(webhook.alerter("https://discord.com/api/webhooks/x").send("hello"))

    assert webhook.posts[0]["body"] == {"content": "hello"}


def test_without_a_webhook_alerts_are_only_logged(webhook, health_logs):
    asyncio.run(webhook.alerter(None).send("hello"))

    assert webhook.posts == []
    assert "hello" in health_logs.text


def test_a_failing_webhook_does_not_raise(health_logs):
    broken = FakeWebhook(status=500)

    asyncio.run(broken.alerter().send("hello"))

    assert len(broken.posts) == 1
    assert "Could not send the alert" in health_logs.text
