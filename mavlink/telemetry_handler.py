import threading
from typing import Any

from core.interfaces import IEventBus


class TelemetryHandler:
    """Tracks and publishes vehicle telemetry (depth/altitude, armed state, flight mode) (R23)."""

    def __init__(self, event_bus: IEventBus):
        self.bus = event_bus
        self._lock = threading.Lock()
        self._altitude_m: float = 0.0
        self._depth_m: float = 0.0
        self._armed: bool = False
        self._mode: str = "UNKNOWN"

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "altitude_m": self._altitude_m,
                "depth_m": self._depth_m,
                "armed": self._armed,
                "mode": self._mode,
            }

    def update_from_vfr_hud(self, msg: Any) -> None:
        """Update altitude and depth from VFR_HUD message (ArduSub reports alt in meters; underwater alt <= 0)."""
        alt = round(float(getattr(msg, "alt", 0.0)), 2)
        depth = round(max(0.0, -alt), 2)
        with self._lock:
            self._altitude_m = alt
            self._depth_m = depth
        self._publish()

    def update_from_global_position(self, msg: Any) -> None:
        """Update altitude and depth from GLOBAL_POSITION_INT (relative_alt is in millimeters)."""
        rel_alt_mm = float(getattr(msg, "relative_alt", 0.0))
        alt = round(rel_alt_mm / 1000.0, 2)
        depth = round(max(0.0, -alt), 2)
        with self._lock:
            self._altitude_m = alt
            self._depth_m = depth
        self._publish()

    def update_state(self, armed: bool, mode: str) -> None:
        """Update armed state and flight mode from HEARTBEAT."""
        with self._lock:
            changed = (self._armed != armed) or (self._mode != mode)
            self._armed = armed
            self._mode = mode
        if changed:
            self._publish()

    def _publish(self) -> None:
        self.bus.publish("TELEMETRY_UPDATED", self.get_snapshot())
