import threading
import time
from typing import Any

from pymavlink import mavutil

from core.interfaces import IEventBus

# Standard ArduSub custom_mode IDs
ARDUSUB_MODES: dict[str, int] = {
    "STABILIZE": 0,
    "ACRO": 1,
    "ALT_HOLD": 2,
    "DEPTH_HOLD": 2,  # Alias for ALT_HOLD in ArduSub
    "AUTO": 3,
    "GUIDED": 4,
    "CIRCLE": 7,
    "SURFACE": 9,
    "POSHOLD": 16,
    "MANUAL": 19,
}

ARDUSUB_MODE_NAMES: dict[int, str] = {
    0: "STABILIZE",
    1: "ACRO",
    2: "DEPTH_HOLD",
    3: "AUTO",
    4: "GUIDED",
    7: "CIRCLE",
    9: "SURFACE",
    16: "POSHOLD",
    19: "MANUAL",
}

MAV_RESULT_NAMES: dict[int, str] = {
    0: "ACCEPTED",
    1: "TEMPORARILY_REJECTED",
    2: "DENIED",
    3: "UNSUPPORTED",
    4: "FAILED",
    5: "IN_PROGRESS",
    6: "CANCELLED",
}


class CommandHandler:
    """Handles confirmed Arm/Disarm and Flight-Mode commands (R21)."""

    def __init__(self, event_bus: IEventBus, command_timeout_sec: float = 2.0):
        self.bus = event_bus
        self.command_timeout_sec = command_timeout_sec
        self._lock = threading.Lock()

        self._armed: bool = False
        self._current_mode: str = "UNKNOWN"
        self._current_custom_mode: int = -1

        self._pending_arm: dict[str, Any] | None = None
        self._pending_mode: dict[str, Any] | None = None

    @property
    def is_armed(self) -> bool:
        with self._lock:
            return self._armed

    @property
    def current_mode(self) -> str:
        with self._lock:
            return self._current_mode

    def request_arm_disarm(
        self,
        master: Any,
        target_system: int,
        target_component: int,
        arm: bool,
    ) -> None:
        """Send MAV_CMD_COMPONENT_ARM_DISARM and wait for confirmation."""
        if master is None:
            self.bus.publish(
                "COMMAND_FAILED",
                {"command": "ARM" if arm else "DISARM", "reason": "Vehicle not connected"},
            )
            return

        param1 = 1.0 if arm else 0.0
        with self._lock:
            self._pending_arm = {
                "target_armed": arm,
                "deadline": time.monotonic() + self.command_timeout_sec,
            }

        master.mav.command_long_send(
            target_system,
            target_component,
            mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
            0,
            param1,
            0, 0, 0, 0, 0, 0,
        )

    def request_mode_change(
        self,
        master: Any,
        target_system: int,
        mode_name: str,
    ) -> None:
        """Send SET_MODE for ArduSub flight modes and wait for confirmation."""
        normalized = mode_name.strip().upper()
        if normalized not in ARDUSUB_MODES:
            self.bus.publish(
                "COMMAND_FAILED",
                {"command": f"MODE:{normalized}", "reason": f"Unsupported mode '{normalized}'"},
            )
            return

        if master is None:
            self.bus.publish(
                "COMMAND_FAILED",
                {"command": f"MODE:{normalized}", "reason": "Vehicle not connected"},
            )
            return

        custom_mode_id = ARDUSUB_MODES[normalized]
        canonical_name = ARDUSUB_MODE_NAMES.get(custom_mode_id, normalized)

        with self._lock:
            self._pending_mode = {
                "target_mode_id": custom_mode_id,
                "target_mode_name": canonical_name,
                "deadline": time.monotonic() + self.command_timeout_sec,
            }

        master.mav.set_mode_send(
            target_system,
            mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
            custom_mode_id,
        )

    def handle_command_ack(self, msg: Any) -> None:
        """Confirm or reject pending commands using COMMAND_ACK."""
        command_id = getattr(msg, "command", -1)
        result = getattr(msg, "result", -1)
        accepted = result == mavutil.mavlink.MAV_RESULT_ACCEPTED
        result_label = MAV_RESULT_NAMES.get(result, f"CODE_{result}")

        event_to_publish: tuple[str, dict[str, Any]] | None = None

        with self._lock:
            if command_id == mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM and self._pending_arm:
                target_armed = self._pending_arm["target_armed"]
                self._pending_arm = None
                if accepted:
                    self._armed = target_armed
                    event_to_publish = (
                        "ARM_STATE_CHANGED",
                        {"armed": target_armed, "source": "COMMAND_ACK"},
                    )
                else:
                    event_to_publish = (
                        "COMMAND_FAILED",
                        {
                            "command": "ARM" if target_armed else "DISARM",
                            "reason": f"Rejected by vehicle ({result_label})",
                        },
                    )

            elif command_id == mavutil.mavlink.MAV_CMD_DO_SET_MODE and self._pending_mode:
                target_name = self._pending_mode["target_mode_name"]
                target_id = self._pending_mode["target_mode_id"]
                self._pending_mode = None
                if accepted:
                    self._current_custom_mode = target_id
                    self._current_mode = target_name
                    event_to_publish = (
                        "MODE_CHANGED",
                        {"mode": target_name, "custom_mode": target_id, "source": "COMMAND_ACK"},
                    )
                else:
                    event_to_publish = (
                        "COMMAND_FAILED",
                        {
                            "command": f"MODE:{target_name}",
                            "reason": f"Rejected by vehicle ({result_label})",
                        },
                    )

        if event_to_publish:
            self.bus.publish(*event_to_publish)

    def update_from_heartbeat(self, base_mode: int, custom_mode: int) -> None:
        """Confirm armed state and flight mode directly from vehicle HEARTBEAT."""
        armed_now = bool(base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
        mode_name = ARDUSUB_MODE_NAMES.get(custom_mode, f"MODE_{custom_mode}")

        events: list[tuple[str, dict[str, Any]]] = []

        with self._lock:
            if self._pending_arm is not None and self._pending_arm["target_armed"] == armed_now:
                self._pending_arm = None
                self._armed = armed_now
                events.append(("ARM_STATE_CHANGED", {"armed": armed_now, "source": "HEARTBEAT"}))
            elif armed_now != self._armed:
                self._armed = armed_now
                events.append(("ARM_STATE_CHANGED", {"armed": armed_now, "source": "HEARTBEAT"}))

            if (
                self._pending_mode is not None
                and self._pending_mode["target_mode_id"] == custom_mode
            ):
                self._pending_mode = None
                self._current_custom_mode = custom_mode
                self._current_mode = mode_name
                events.append(
                    (
                        "MODE_CHANGED",
                        {"mode": mode_name, "custom_mode": custom_mode, "source": "HEARTBEAT"},
                    )
                )
            elif custom_mode != self._current_custom_mode:
                self._current_custom_mode = custom_mode
                self._current_mode = mode_name
                events.append(
                    (
                        "MODE_CHANGED",
                        {"mode": mode_name, "custom_mode": custom_mode, "source": "HEARTBEAT"},
                    )
                )

        for event_type, payload in events:
            self.bus.publish(event_type, payload)

    def check_timeouts(self) -> None:
        """Publish COMMAND_FAILED if a pending command isn't confirmed in time."""
        now = time.monotonic()
        events: list[tuple[str, dict[str, Any]]] = []

        with self._lock:
            if self._pending_arm and now > self._pending_arm["deadline"]:
                action = "ARM" if self._pending_arm["target_armed"] else "DISARM"
                self._pending_arm = None
                events.append(
                    (
                        "COMMAND_FAILED",
                        {"command": action, "reason": "Confirmation timeout"},
                    )
                )

            if self._pending_mode and now > self._pending_mode["deadline"]:
                target = self._pending_mode["target_mode_name"]
                self._pending_mode = None
                events.append(
                    (
                        "COMMAND_FAILED",
                        {"command": f"MODE:{target}", "reason": "Confirmation timeout"},
                    )
                )

        for event_type, payload in events:
            self.bus.publish(event_type, payload)
