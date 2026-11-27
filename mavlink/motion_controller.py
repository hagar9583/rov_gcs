import threading
from typing import Any


class MotionController:
    """Translates controller axes and held keyboard keys into 4-DOF motion (R22)."""

    def __init__(
        self,
        motion_key_bindings: dict[str, list[Any]] | None = None,
        keyboard_speed: float = 0.6,
    ):
        self._lock = threading.Lock()
        self.keyboard_speed = max(0.0, min(1.0, keyboard_speed))

        default_keys: dict[str, list[Any]] = {
            "w": ["surge", 1.0],
            "s": ["surge", -1.0],
            "d": ["sway", 1.0],
            "a": ["sway", -1.0],
            "space": ["heave", 1.0],
            "left ctrl": ["heave", -1.0],
            "e": ["yaw", 1.0],
            "q": ["yaw", -1.0],
        }
        raw_bindings = motion_key_bindings if motion_key_bindings is not None else default_keys
        self.motion_key_bindings: dict[str, tuple[str, float]] = {
            k.lower(): (str(v[0]).lower(), float(v[1])) for k, v in raw_bindings.items()
        }

        self._joy_axes: dict[str, float] = {
            "surge": 0.0,
            "sway": 0.0,
            "heave": 0.0,
            "yaw": 0.0,
        }
        self._held_keys: set[str] = set()

    def update_joystick_axes(self, mapped_axes: dict[str, float]) -> None:
        """Store latest normalized [-1.0, 1.0] controller axes."""
        with self._lock:
            for dof in ("surge", "sway", "heave", "yaw"):
                if dof in mapped_axes:
                    self._joy_axes[dof] = max(-1.0, min(1.0, float(mapped_axes[dof])))

    def handle_key_down(self, key_name: str) -> None:
        key = key_name.lower()
        if key in self.motion_key_bindings:
            with self._lock:
                self._held_keys.add(key)

    def handle_key_up(self, key_name: str) -> None:
        key = key_name.lower()
        with self._lock:
            self._held_keys.discard(key)

    def zero_all(self) -> None:
        """Immediately reset all 4-DOF motion axes to neutral."""
        with self._lock:
            for dof in self._joy_axes:
                self._joy_axes[dof] = 0.0
            self._held_keys.clear()

    def get_normalized_motion(self) -> dict[str, float]:
        """Combine controller axes and held keyboard keys into clamped [-1.0, 1.0] 4-DOF values."""
        with self._lock:
            combined = dict(self._joy_axes)
            for key in self._held_keys:
                dof, direction = self.motion_key_bindings[key]
                if dof in combined:
                    combined[dof] += direction * self.keyboard_speed

        return {
            dof: round(max(-1.0, min(1.0, val)), 3) for dof, val in combined.items()
        }

    def get_manual_control_values(self) -> tuple[int, int, int, int, int]:
        """Convert normalized 4-DOF values into ArduSub MANUAL_CONTROL (x, y, z, r, buttons)."""
        norm = self.get_normalized_motion()
        x = int(round(norm["surge"] * 1000.0))          # [-1000, 1000], 0 = neutral
        y = int(round(norm["sway"] * 1000.0))           # [-1000, 1000], 0 = neutral
        z = int(round(500.0 + (norm["heave"] * 500.0))) #, 500 = neutral in ArduSub
        r = int(round(norm["yaw"] * 1000.0))            # [-1000, 1000], 0 = neutral
        return x, y, z, r, 0
