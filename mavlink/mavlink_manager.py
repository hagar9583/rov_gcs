import logging
import threading
import time
from typing import Any

from pymavlink import mavutil

from core.interfaces import IEventBus, IVehicleLink


class MavlinkManager(IVehicleLink):
    """Manages MAVLink vehicle connection and heartbeat monitoring (R20)."""

    def __init__(
        self,
        event_bus: IEventBus,
        rov_ip: str = "192.168.2.2",
        mavlink_port: int = 14550,
        connection_protocol: str = "udpout",
        gcs_heartbeat_hz: float = 1.0,
        heartbeat_timeout_sec: float = 3.0,
        source_system: int = 255,
        source_component: int = 190,
        connection_factory: Any = None,
    ):
        self.bus = event_bus
        self.logger = logging.getLogger("ROV_GCS.MAVLink")

        self.connection_string = self._build_connection_string(
            connection_protocol, rov_ip, mavlink_port
        )
        self.gcs_heartbeat_period = 1.0 / max(gcs_heartbeat_hz, 0.1)
        self.heartbeat_timeout_sec = heartbeat_timeout_sec
        self.source_system = source_system
        self.source_component = source_component
        self._connection_factory = connection_factory or mavutil.mavlink_connection

        self._master: Any = None
        self._conn_lock = threading.Lock()
        self._stop_event = threading.Event()

        self._connected = False
        self._last_vehicle_heartbeat: float = 0.0
        self._target_system: int = 1
        self._target_component: int = 1

        self._rx_thread = threading.Thread(
            target=self._run_receive_loop, name="MavlinkRxThread", daemon=True
        )
        self._hb_thread = threading.Thread(
            target=self._run_heartbeat_loop, name="MavlinkHeartbeatThread", daemon=True
        )

    @staticmethod
    def _build_connection_string(protocol: str, ip: str, port: int) -> str:
        if protocol == "udpin":
            return f"udpin:0.0.0.0:{port}"
        return f"{protocol}:{ip}:{port}"

    def is_connected(self) -> bool:
        with self._conn_lock:
            return self._connected

    def start(self) -> None:
        """Initialize MAVLink socket and launch Rx + Heartbeat threads."""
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

    def stop(self) -> None:
        """Stop MAVLink background threads and close socket cleanly."""
        self._stop_event.set()
        if self._rx_thread.is_alive():
            self._rx_thread.join(timeout=2.0)
        if self._hb_thread.is_alive():
            self._hb_thread.join(timeout=2.0)

        with self._conn_lock:
            if self._master is not None:
                try:
                    self._master.close()
                except Exception:
                    pass
                self._master = None
            self._connected = False

        self.logger.info("MAVLink manager stopped.")

    def _run_heartbeat_loop(self) -> None:
        """Send 1 Hz GCS heartbeat and monitor vehicle heartbeat timeout (R20)."""
        while not self._stop_event.is_set():
            start_time = time.perf_counter()

            self._send_gcs_heartbeat()
            self._check_heartbeat_timeout()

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
            self.bus.publish(
                "MAVLINK_DISCONNECTED",
                {
                    "reason": f"Heartbeat timeout (> {self.heartbeat_timeout_sec:.1f}s)",
                    "connection": self.connection_string,
                },
            )

    def _run_receive_loop(self) -> None:
        """Continuously receive MAVLink packets from the vehicle."""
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
        """Dispatch incoming MAVLink messages (extended in R21 & R23)."""
        if msg_type == "HEARTBEAT":
            self._process_vehicle_heartbeat(msg)

    def _process_vehicle_heartbeat(self, msg: Any) -> None:
        # Ignore heartbeats broadcast by GCS nodes
        if getattr(msg, "type", None) == mavutil.mavlink.MAV_TYPE_GCS:
            return

        now = time.monotonic()
        newly_connected = False
        sys_id = msg.get_srcSystem()
        comp_id = msg.get_srcComponent()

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

        self.bus.publish(
            "MAVLINK_HEARTBEAT",
            {
                "system_id": sys_id,
                "component_id": comp_id,
                "base_mode": getattr(msg, "base_mode", 0),
                "custom_mode": getattr(msg, "custom_mode", 0),
                "system_status": getattr(msg, "system_status", 0),
            },
        )
