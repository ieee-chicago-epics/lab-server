"""Keeps track of which browsers are watching which session, and sends them events."""

import logging
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class Connection(Protocol):
    """What the hub needs from a browser WebSocket (FastAPI's WebSocket fits)."""

    async def send_json(self, data: Any) -> None: ...


class Hub:
    def __init__(self) -> None:
        self._connections: dict[str, set[Connection]] = {}
        # The last state each station reported, so a browser that connects later gets it.
        self.station_states: dict[str, str] = {}

    def connect(self, session_id: str, connection: Connection) -> None:
        self._connections.setdefault(session_id, set()).add(connection)

    def disconnect(self, session_id: str, connection: Connection) -> None:
        connections = self._connections.get(session_id)
        if connections is None:
            return
        connections.discard(connection)
        if not connections:
            del self._connections[session_id]

    async def send(self, session_id: str, event: dict[str, Any]) -> None:
        """Send an event to every browser watching this session, and nobody else."""
        for connection in list(self._connections.get(session_id, ())):
            try:
                await connection.send_json(event)
            except Exception:  # the browser went away; drop it
                logger.info("Dropping a closed connection for session %s", session_id)
                self.disconnect(session_id, connection)


hub = Hub()


def get_hub() -> Hub:
    """FastAPI dependency. Tests can replace it."""
    return hub
