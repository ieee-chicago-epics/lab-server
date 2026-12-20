import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db.database import SessionLocal
from app.realtime.hub import hub
from app.realtime.router import router as realtime_router
from app.runs.router import router as runs_router
from app.sessions.ending import end_expired_sessions_forever
from app.sessions.router import router as sessions_router
from app.stations.events import start_listeners
from app.stations.health import check_stations_forever
from app.stations.router import router as stations_router
from app.tracks.router import router as tracks_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Listen to every station's event stream while the app runs.
    tasks = start_listeners(SessionLocal, hub)
    # End sessions whose time is up.
    tasks.append(asyncio.create_task(end_expired_sessions_forever(SessionLocal, hub)))
    # Mark stations offline when heartbeats stop, and send alerts.
    tasks.append(asyncio.create_task(check_stations_forever(SessionLocal, hub)))
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="lab-server", lifespan=lifespan)
app.include_router(tracks_router)
app.include_router(stations_router)
app.include_router(sessions_router)
app.include_router(runs_router)
app.include_router(realtime_router)


@app.get("/health")
def health() -> dict[str, bool]:
    return {"ok": True}
