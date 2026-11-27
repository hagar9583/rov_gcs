import logging
import time

from core.interfaces import IEventBus


class ConsoleMonitor:
    """Headless operator console that logs EventBus events."""

    def __init__(self, event_bus: IEventBus):
        self.bus = event_bus
        self.logger = logging.getLogger("ROV_GCS.Monitor")
        self._last_telemetry_log: float = 0.0
        self._last_telemetry_state: tuple | None = None

    def register(self) -> None:
        # Phase 1 events
        self.bus.subscribe("CONTROLLER_CONNECTED", self._on_connected)
        self.bus.subscribe("CONTROLLER_DISCONNECTED", self._on_disconnected)
        self.bus.subscribe("CONTROLLER_ERROR", self._on_error)
        self.bus.subscribe("PROFILE_LOADED", self._on_profile_loaded)
        self.bus.subscribe("PROFILE_RELOADED", self._on_profile_reloaded)
        self.bus.subscribe("PROFILE_ERROR", self._on_error)
        self.bus.subscribe("MAPPED_INPUT", self._on_mapped_input)
        self.bus.subscribe("KEY_DOWN", self._on_key_down)
        self.bus.subscribe("KEY_UP", self._on_key_up)

        # Phase 2 MAVLink events (R20 & R21)
        self.bus.subscribe("MAVLINK_CONNECTED", self._on_mavlink_connected)
        self.bus.subscribe("MAVLINK_DISCONNECTED", self._on_mavlink_disconnected)
        self.bus.subscribe("MAVLINK_ERROR", self._on_error)
        self.bus.subscribe("ARM_STATE_CHANGED", self._on_arm_state_changed)
        self.bus.subscribe("MODE_CHANGED", self._on_mode_changed)
        self.bus.subscribe("COMMAND_FAILED", self._on_command_failed)

        self.bus.subscribe("MOTION_UPDATED", self._on_motion_updated)
        # Inside register():
        self.bus.subscribe("TELEMETRY_UPDATED", self._on_telemetry_updated)

        self.bus.subscribe("FAILSAFE_TRIGGERED", self._on_failsafe_triggered)

        self.bus.subscribe("ADMIN_RESPONSE", self._on_admin_response)
        self.bus.subscribe("ADMIN_ERROR", self._on_admin_error)

    def _on_admin_response(self, data: dict) -> None:
        action = data.get("action", "unknown")
        if action == "status":
            self.logger.info(
                "ADMIN STATUS  | platform=%s uptime=%ss services=%s",
                data.get("platform"),
                data.get("uptime_sec"),
                data.get("services"),
            )
        else:
            self.logger.warning(
                "ADMIN OK      | action=%s -> %s",
                action,
                data.get("message", "Success"),
            )

    def _on_admin_error(self, data: dict) -> None:
        self.logger.error(
            "ADMIN ERROR   | action=%s -> %s",
            data.get("action", "unknown"),
            data.get("error", "Unknown error"),
        )


    def _on_failsafe_triggered(self, data: dict) -> None:
        self.logger.error(
            "FAILSAFE ALERT | %s -> Neutral controls set %s (sent=%s)",
            data["reason"],
            data["controls"],
            data["neutral_sent"],
        )

    def _on_telemetry_updated(self, data: dict) -> None:
        now = time.monotonic()
        state = (data["depth_m"], data["altitude_m"], data["armed"], data["mode"])

        # Log immediately if armed/mode changes, or at most once per second for depth/altitude
        state_changed = (
            self._last_telemetry_state is None
            or state[2:] != self._last_telemetry_state[2:]
        )
        if state_changed or (now - self._last_telemetry_log) >= 1.0:
            self._last_telemetry_log = now
            self._last_telemetry_state = state
            self.logger.info(
                "TELEMETRY     | depth=%.2fm | alt=%.2fm | armed=%s | mode=%s",
                data["depth_m"],
                data["altitude_m"],
                data["armed"],
                data["mode"],
            )



    def _on_motion_updated(self, data: dict) -> None:
        self.logger.info(
            "4-DOF MOTION  | surge=%.2f sway=%.2f heave=%.2f yaw=%.2f",
            data["surge"], data["sway"], data["heave"], data["yaw"],
        )


    def _on_connected(self, data: dict) -> None:
        self.logger.info("OPERATOR ALERT | Controller connected: %s", data["name"])

    def _on_disconnected(self, data: dict) -> None:
        self.logger.warning(
            "OPERATOR ALERT | Controller disconnected! (%s)",
            data.get("reason", "Unplugged"),
        )

    def _on_error(self, data: dict) -> None:
        self.logger.error("System error: %s", data)

    def _on_profile_loaded(self, data: dict) -> None:
        self.logger.info(
            "Loaded profile '%s' for %s (deadzone=%s)",
            data["profile_name"],
            data["controller"],
            data["deadzone"],
        )

    def _on_profile_reloaded(self, data: dict) -> None:
        self.logger.info(
            "LIVE RELOAD | Updated profile '%s' without restart (deadzone=%s)",
            data["profile_name"],
            data["deadzone"],
        )

    def _on_mapped_input(self, data: dict) -> None:
        active_axes = {k: v for k, v in data["axes"].items() if v != 0.0}
        active_btns = {k: v for k, v in data["buttons"].items() if v == 1}
        if active_axes or active_btns:
            self.logger.info(
                "[%s] Axes: %s | Btns: %s",
                data["profile"],
                active_axes,
                active_btns,
            )

    def _on_key_down(self, data: dict) -> None:
        self.logger.info("[KEY DOWN] %s", data["key"])

    def _on_key_up(self, data: dict) -> None:
        self.logger.info("[KEY UP] %s", data["key"])

    def _on_mavlink_connected(self, data: dict) -> None:
        self.logger.info(
            "VEHICLE LINK | MAVLink connected (sys=%s, comp=%s) via %s",
            data["system_id"],
            data["component_id"],
            data["connection"],
        )

    def _on_mavlink_disconnected(self, data: dict) -> None:
        self.logger.warning(
            "VEHICLE LINK | MAVLink disconnected! (%s)",
            data.get("reason", "Unknown"),
        )

    def _on_arm_state_changed(self, data: dict) -> None:
        state_str = "ARMED" if data["armed"] else "DISARMED"
        self.logger.warning(
            "VEHICLE STATE | ROV is now %s (confirmed via %s)",
            state_str,
            data.get("source", "MAVLink"),
        )

    def _on_mode_changed(self, data: dict) -> None:
        self.logger.info(
            "VEHICLE MODE  | Flight mode confirmed: %s (via %s)",
            data["mode"],
            data.get("source", "MAVLink"),
        )

    def _on_command_failed(self, data: dict) -> None:
        self.logger.error(
            "COMMAND FAILED | %s -> %s",
            data["command"],
            data["reason"],
        )
