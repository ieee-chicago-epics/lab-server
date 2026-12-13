from fastapi import FastAPI

from app.runs.router import router as runs_router
from app.sessions.router import router as sessions_router
from app.stations.router import router as stations_router
from app.tracks.router import router as tracks_router

app = FastAPI(title="lab-server")
app.include_router(tracks_router)
app.include_router(stations_router)
app.include_router(sessions_router)
app.include_router(runs_router)


@app.get("/health")
def health() -> dict[str, bool]:
    return {"ok": True}
