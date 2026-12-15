"""Client for the Station API (see the lab-station README)."""

from collections.abc import AsyncIterator

import httpx

STATION_TIMEOUT_S = 2.0


class StationUnavailable(Exception):
    """The station didn't answer, or answered with something unexpected."""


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

    async def start_run(
        self, address: str, run_id: str, code: str, timeout_s: int, memory_mb: int
    ) -> tuple[bool, str | None]:
        """Ask a station to run code. Returns (accepted, reason), e.g. (False, "busy")."""
        body = {
            "run_id": run_id,
            "code": code,
            "limits": {"timeout_s": timeout_s, "memory_mb": memory_mb},
        }
        data = await self._post(f"{address}/run", body)
        return data.get("accepted") is True, data.get("reason")

    async def stop_run(self, address: str, run_id: str) -> bool:
        """Ask a station to stop a run. Returns the station's "ok"."""
        data = await self._post(f"{address}/stop", {"run_id": run_id})
        return data.get("ok") is True

    async def reset(self, address: str, kind: str) -> bool:
        """Ask a station to reset ("home" or "full"). Returns the station's "accepted"."""
        data = await self._post(f"{address}/reset", {"kind": kind})
        return data.get("accepted") is True

    async def _post(self, url: str, body: dict) -> dict:
        try:
            response = await self.http.post(url, json=body, timeout=STATION_TIMEOUT_S)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise StationUnavailable(str(error)) from error
        if not isinstance(data, dict):
            raise StationUnavailable(f"Unexpected reply from {url}: {data!r}")
        return data


async def get_station_client() -> AsyncIterator[StationClient]:
    """FastAPI dependency. Tests replace it with a fake."""
    async with httpx.AsyncClient() as http:
        yield StationClient(http)
