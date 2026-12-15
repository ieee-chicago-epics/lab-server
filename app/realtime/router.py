from datetime import UTC

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Session as LabSession
from app.realtime.hub import Hub, get_hub

router = APIRouter()

NOT_FOUND_CLOSE_CODE = 4404


@router.websocket("/sessions/{session_id}/stream")
async def stream(
    websocket: WebSocket,
    session_id: str,
    db: Session = Depends(get_db),
    hub: Hub = Depends(get_hub),
) -> None:
    """Live events for one session: run_started, output, run_ended, station_status, timer."""
    session = db.get(LabSession, session_id)
    if session is None:
        await websocket.close(code=NOT_FOUND_CLOSE_CODE, reason="Session not found.")
        return
    ends_at = session.ends_at if session.ends_at.tzinfo else session.ends_at.replace(tzinfo=UTC)
    station_state = hub.station_states.get(session.station_id)
    db.close()  # this connection stays open for a long time; don't hold a database connection

    await websocket.accept()
    hub.connect(session_id, websocket)
    try:
        await websocket.send_json({"type": "timer", "ends_at": ends_at.isoformat()})
        if station_state:
            await websocket.send_json({"type": "station_status", "status": station_state})
        while True:
            await websocket.receive_text()  # the browser sends nothing; this notices a disconnect
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(session_id, websocket)
