"""Client for the Station API (see the lab-station README)."""

from collections.abc import AsyncIterator

import httpx

STATION_TIMEOUT_S = 2.0


class StationClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http

    async def get_state(self, address: str) -> str:
        """Ask a station for its state. Returns "offline" if it doesn't answer properly."""
        try:
            response = await self.http.get(f"{address}/status", timeout=STATION_TIMEOUT_S)
            response.raise_for_status()
            state = response.json().get("state")
        except (httpx.HTTPError, ValueError, AttributeError):
            return "offline"
        return state if isinstance(state, str) else "offline"


async def get_station_client() -> AsyncIterator[StationClient]:
    """FastAPI dependency. Tests replace it with a fake."""
    async with httpx.AsyncClient() as http:
        yield StationClient(http)
