"""The last state each station reported in a heartbeat, and when.

/tracks and /stations read station states from here instead of asking every station for its
status on every request. A station that hasn't sent a heartbeat for OFFLINE_AFTER_S is offline.
"""

import time
from collections.abc import Callable

OFFLINE_AFTER_S = 15.0


class StationTracker:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._started = clock()
        self._states: dict[str, str] = {}
        self._last_seen: dict[str, float] = {}
        # The health each station was last alerted about: "ok", "offline" or "needs_attention".
        self.alerted: dict[str, str] = {}

    def heartbeat(self, station_id: str, state: str) -> None:
        self._states[station_id] = state
        self._last_seen[station_id] = self._clock()

    def is_overdue(self, station_id: str) -> bool:
        """No heartbeat for OFFLINE_AFTER_S. Counts from startup for a station not heard from yet."""
        last_seen = self._last_seen.get(station_id, self._started)
        return self._clock() - last_seen > OFFLINE_AFTER_S

    def state(self, station_id: str) -> str:
        """The robot's last reported state, or "offline" if it isn't sending heartbeats."""
        if station_id not in self._states or self.is_overdue(station_id):
            return "offline"
        return self._states[station_id]


tracker = StationTracker()


def get_tracker() -> StationTracker:
    """FastAPI dependency. Tests replace it."""
    return tracker
