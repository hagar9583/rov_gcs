import logging
import threading
import time
from typing import Any

from pymavlink import mavutil

from core.interfaces import IEventBus, IVehicleLink
from mavlink.command_handler import CommandHandler
from mavlink.motion_controller import MotionController
from mavlink.telemetry_handler import TelemetryHandler


class MavlinkManager(IVehicleLink):
    """Manages MAVLink connection, heartbeats (R20), commands (R21), 4-DOF control (R22), telemetry (R23), and failsafe (R24)."""

    def __init__(
        self,
        event_bus: IEventBus,
        rov_ip: str = "192.168.2.2",
        mavlink_port: int = 14550,
        connection_protocol: str = "udpout",
        control_rate_hz: float = 25.0,
        gcs_heartbeat_hz: float = 1.0,
        heartbeat_timeout_sec: float = 3.0,
        command_timeout_sec: float = 2.0,
        keyboard_speed: float = 0.6,
        source_system: int = 255,
        source_component: int = 190,
        key_bindings: dict[str, str] | None = None,
        motion_key_bindings: dict[str, list[Any]] | None = None,
        connection_factory: Any = None,
    ):
        self.bus = event_bus
        self.logger = logging.getLogger("ROV_GCS.MAVLink")

        self.connection_string = self._build_connection_string(
            connection_protocol, rov_ip, mavlink_port
        )
        self.control_period = 1.0 / max(control_rate_hz, 1.0)
        self.gcs_heartbeat_period = 1.0 / max(gcs_heartbeat_hz, 0.1)
        self.heartbeat_timeout_sec = heartbeat_timeout_sec
        self.source_system = source_system
        self.source_component = source_component
        self.key_bindings = {k.lower(): v.lower() for k, v in (key_bindings or {}).items()}
        self._connection_factory = connection_factory or mavutil.mavlink_connection

        self._master: Any = None
        self._conn_lock = threading.Lock()
        self._stop_event = threading.Event()

        self._connected = False
        self._last_vehicle_heartbeat: float = 0.0
        self._target_system: int = 1
        self._target_component: int = 1

        # R21: Confirmed Arm/Disarm & Flight Mode handler
        self.commands = CommandHandler(self.bus, command_timeout_sec=command_timeout_sec)
        self._prev_buttons: dict[str, int] = {}

        # R23: Vehicle Telemetry handler
        self.telemetry = TelemetryHandler(self.bus)

        # R22: Continuous 4-DOF Motion Controller
        self.motion = MotionController(
            motion_key_bindings=motion_key_bindings,
            keyboard_speed=keyboard_speed,
        )
        self._last_motion_tuple: tuple[int, int, int, int, int] | None = None
        self._active_keyboard_keys: set[str] = set()

        self._rx_thread = threading.Thread(
            target=self._run_receive_loop, name="MavlinkRxThread", daemon=True
        )
        self._hb_thread = threading.Thread(
            target=self._run_heartbeat_loop, name="MavlinkHeartbeatThread", daemon=True
        )
        self._ctrl_thread = threading.Thread(
            target=self._run_control_loop, name="MavlinkControlThread", daemon=True
        )

        # Subscribe to Phase 1 input events & R24 failsafe triggers
        self.bus.subscribe("MAPPED_INPUT", self._on_mapped_input)
        self.bus.subscribe("KEY_DOWN", self._on_key_down)
        self.bus.subscribe("KEY_UP", self._on_key_up)
        self.bus.subscribe("CONTROLLER_DISCONNECTED", self._on_controller_disconnected)

    @staticmethod
    def _build_connection_string(protocol: str, ip: str, port: int) -> str:
        if protocol == "udpin":
            return f"udpin:0.0.0.0:{port}"
        return f"{protocol}:{ip}:{port}"

    def is_connected(self) -> bool:
        with self._conn_lock:
            return self._connected

    # --- Public R21 Command API ---

    def arm(self) -> None:
        with self._conn_lock:
            master = self._master if self._connected else None
            sys_id, comp_id = self._target_system, self._target_component
        self.commands.request_arm_disarm(master, sys_id, comp_id, arm=True)

    def disarm(self) -> None:
        with self._conn_lock:
            master = self._master if self._connected else None
            sys_id, comp_id = self._target_system, self._target_component
        self.commands.request_arm_disarm(master, sys_id, comp_id, arm=False)

    def toggle_arm(self) -> None:
        if self.commands.is_armed:
            self.disarm()
        else:
            self.arm()

    def set_mode(self, mode_name: str) -> None:
        with self._conn_lock:
            master = self._master if self._connected else None
            sys_id = self._target_system
        self.commands.request_mode_change(master, sys_id, mode_name)

    # --- R24 Failsafe Handler ---

    def trigger_failsafe(self, reason: str, send_neutral_now: bool = True) -> None:
        """Zero all 4-DOF outputs, transmit immediate neutral command if connected, and alert operator (R24)."""
        self.motion.zero_all()
        self._prev_buttons.clear()
        self._publish_motion_if_changed()

        if send_neutral_now:
            self._send_manual_control()

        self.bus.publish(
            "FAILSAFE_TRIGGERED",
            {
                "reason": reason,
                "neutral_sent": send_neutral_now and self.is_connected(),
                "controls": {"x": 0, "y": 0, "z": 500, "r": 0},
            },
        )

    def _on_controller_disconnected(self, data: dict[str, Any]) -> None:
        """If controller disconnects and no keyboard movement keys are held, engage neutral failsafe (R24)."""
        if not self._active_keyboard_keys:
            device = data.get("name", "Controller")
            self.trigger_failsafe(
                reason=f"Input lost ({device} unplugged, no active keyboard input)",
                send_neutral_now=True,
            )

    # --- Input Event Handlers (Phase 1 -> Phase 2 Bridge) ---

    def _dispatch_action(self, action: str) -> None:
        action = action.lower()
        if action == "arm":
            self.arm()
        elif action == "disarm":
            self.disarm()
        elif action == "toggle_arm":
            self.toggle_arm()
        elif action.startswith("mode_"):
            mode_name = action.removeprefix("mode_")
            self.set_mode(mode_name)

    def _publish_motion_if_changed(self) -> None:
        current = self.motion.get_manual_control_values()
        if current != self._last_motion_tuple:
            self._last_motion_tuple = current
            norm = self.motion.get_normalized_motion()
            self.bus.publish("MOTION_UPDATED", norm)

    def _on_mapped_input(self, data: dict[str, Any]) -> None:
        self.motion.update_joystick_axes(data.get("axes", {}))
        self._publish_motion_if_changed()

        buttons = data.get("buttons", {})
        for action, state in buttons.items():
            prev = self._prev_buttons.get(action, 0)
            if state == 1 and prev == 0:
                self._dispatch_action(action)
        self._prev_buttons = dict(buttons)

    def _on_key_down(self, data: dict[str, Any]) -> None:
        key = data.get("key", "").lower()
        if key in self.motion.motion_key_bindings:
            self._active_keyboard_keys.add(key)
        self.motion.handle_key_down(key)
        self._publish_motion_if_changed()

        action = self.key_bindings.get(key)
        if action:
            self._dispatch_action(action)

    def _on_key_up(self, data: dict[str, Any]) -> None:
        key = data.get("key", "").lower()
        self._active_keyboard_keys.discard(key)
        self.motion.handle_key_up(key)
        self._publish_motion_if_changed()

    # --- Lifecycle & Threads ---

    def start(self) -> None:
        try:
            self._master = self._connection_factory(
                self.connection_string,
                source_system=self.source_system,
                source_component=self.source_component,
            )
            self.logger.info("MAVLink socket opened on %s", self.connection_string)
        except Exception as err:
            self.logger.error("Failed to open MAVLink connection: %s", err)
            self.bus.publish("MAVLINK_ERROR", {"error": str(err)})
            return

        self._stop_event.clear()
        self._rx_thread.start()
        self._hb_thread.start()
        self._ctrl_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        for thread in (self._ctrl_thread, self._rx_thread, self._hb_thread):
            if thread.is_alive():
                thread.join(timeout=2.0)

        self.motion.zero_all()
        with self._conn_lock:
            if self._master is not None:
                try:
                    self._master.close()
                except Exception:
                    pass
                self._master = None
            self._connected = False

        self.logger.info("MAVLink manager stopped.")

    def _run_control_loop(self) -> None:
        """Continuously transmit 4-DOF MANUAL_CONTROL packets at a steady rate (R22)."""
        while not self._stop_event.is_set():
            start_time = time.perf_counter()

            self._send_manual_control()

            elapsed = time.perf_counter() - start_time
            sleep_time = self.control_period - elapsed
            if sleep_time > 0:
                self._stop_event.wait(sleep_time)

    def _send_manual_control(self) -> None:
        x, y, z, r, buttons = self.motion.get_manual_control_values()
        with self._conn_lock:
            if self._master is None or not self._connected:
                return
            try:
                self._master.mav.manual_control_send(
                    self._target_system,
                    x,
                    y,
                    z,
                    r,
                    buttons,
                )
            except Exception as err:
                self.logger.debug("MANUAL_CONTROL send failed: %s", err)

    def _run_heartbeat_loop(self) -> None:
        while not self._stop_event.is_set():
            start_time = time.perf_counter()

            self._send_gcs_heartbeat()
            self._check_heartbeat_timeout()
            self.commands.check_timeouts()

            elapsed = time.perf_counter() - start_time
            sleep_time = self.gcs_heartbeat_period - elapsed
            if sleep_time > 0:
                self._stop_event.wait(sleep_time)

    def _send_gcs_heartbeat(self) -> None:
        with self._conn_lock:
            if self._master is None:
                return
            try:
                self._master.mav.heartbeat_send(
                    mavutil.mavlink.MAV_TYPE_GCS,
                    mavutil.mavlink.MAV_AUTOPILOT_INVALID,
                    0,
                    0,
                    mavutil.mavlink.MAV_STATE_ACTIVE,
                )
            except Exception as err:
                self.logger.debug("GCS heartbeat send failed: %s", err)

    def _check_heartbeat_timeout(self) -> None:
        now = time.monotonic()
        should_publish_disconnect = False

        with self._conn_lock:
            if self._connected and (now - self._last_vehicle_heartbeat) > self.heartbeat_timeout_sec:
                self._connected = False
                should_publish_disconnect = True

        if should_publish_disconnect:
            reason = f"Heartbeat timeout (> {self.heartbeat_timeout_sec:.1f}s)"
            self.bus.publish(
                "MAVLINK_DISCONNECTED",
                {
                    "reason": reason,
                    "connection": self.connection_string,
                },
            )
            # R24: Zero controls & alert operator when MAVLink link drops
            self.trigger_failsafe(
                reason=f"MAVLink link lost ({reason})",
                send_neutral_now=False,
            )

    def _run_receive_loop(self) -> None:
        while not self._stop_event.is_set():
            msg = None
            with self._conn_lock:
                if self._master is not None:
                    try:
                        msg = self._master.recv_match(blocking=False)
                    except Exception as err:
                        self.logger.debug("MAVLink recv error: %s", err)

            if msg is None:
                self._stop_event.wait(0.005)
                continue

            msg_type = msg.get_type()
            if msg_type == "BAD_DATA":
                continue

            self._handle_incoming_message(msg, msg_type)

    def _handle_incoming_message(self, msg: Any, msg_type: str) -> None:
        if msg_type == "HEARTBEAT":
            self._process_vehicle_heartbeat(msg)
        elif msg_type == "COMMAND_ACK":
            self.commands.handle_command_ack(msg)
        elif msg_type == "VFR_HUD":
            self.telemetry.update_from_vfr_hud(msg)
        elif msg_type == "GLOBAL_POSITION_INT":
            self.telemetry.update_from_global_position(msg)

    def _process_vehicle_heartbeat(self, msg: Any) -> None:
        if getattr(msg, "type", None) == mavutil.mavlink.MAV_TYPE_GCS:
            return

        now = time.monotonic()
        newly_connected = False
        sys_id = msg.get_srcSystem()
        comp_id = msg.get_srcComponent()
        base_mode = getattr(msg, "base_mode", 0)
        custom_mode = getattr(msg, "custom_mode", 0)

        with self._conn_lock:
            self._last_vehicle_heartbeat = now
            self._target_system = sys_id
            self._target_component = comp_id
            if not self._connected:
                self._connected = True
                newly_connected = True

        if newly_connected:
            self.bus.publish(
                "MAVLINK_CONNECTED",
                {
                    "system_id": sys_id,
                    "component_id": comp_id,
                    "autopilot": getattr(msg, "autopilot", -1),
                    "vehicle_type": getattr(msg, "type", -1),
                    "connection": self.connection_string,
                },
            )

        self.commands.update_from_heartbeat(base_mode, custom_mode)
        self.telemetry.update_state(
            armed=self.commands.is_armed,
            mode=self.commands.current_mode,
        )

        self.bus.publish(
            "MAVLINK_HEARTBEAT",
            {
                "system_id": sys_id,
                "component_id": comp_id,
                "base_mode": base_mode,
                "custom_mode": custom_mode,
                "system_status": getattr(msg, "system_status", 0),
            },
        )
