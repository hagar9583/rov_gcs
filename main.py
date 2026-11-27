import time

from admin.admin_client import AdminClient
from core.config_loader import load_config
from core.event_bus import EventBus
from core.logger import setup_logger
from input.input_manager import InputManager
from mavlink.mavlink_manager import MavlinkManager
from ui.console_monitor import ConsoleMonitor


def main() -> None:
    # 1. Load external configuration
    config = load_config("config/config.json")
    input_cfg = config["input"]
    log_cfg = config["logging"]
    net_cfg = config["network"]
    mav_cfg = config.get("mavlink", {})
    admin_cfg = config.get("admin", {})

    # 2. Initialize console + rotating file logger
    logger = setup_logger(log_cfg)
    logger.info("Starting ROV Ground Control Station (Phase 2)")

    # 3. Initialize EventBus & Headless Monitor
    bus = EventBus()
    monitor = ConsoleMonitor(bus)
    monitor.register()

    # 4. Initialize InputManager (Phase 1)
    input_mgr = InputManager(
        event_bus=bus,
        poll_rate_hz=input_cfg["poll_rate_hz"],
        default_deadzone=input_cfg["default_deadzone"],
        profiles_dir=input_cfg["profiles_dir"],
    )
    input_mgr.start()

    # 5. Initialize MavlinkManager (Phase 2 - R20, R21, R22, R23, R24)
    mavlink_mgr = MavlinkManager(
        event_bus=bus,
        rov_ip=net_cfg["rov_ip"],
        mavlink_port=net_cfg["mavlink_port"],
        connection_protocol=mav_cfg.get("connection_protocol", "udpout"),
        control_rate_hz=mav_cfg.get("control_rate_hz", 25.0),
        gcs_heartbeat_hz=mav_cfg.get("gcs_heartbeat_hz", 1.0),
        heartbeat_timeout_sec=mav_cfg.get("heartbeat_timeout_sec", 3.0),
        command_timeout_sec=mav_cfg.get("command_timeout_sec", 2.0),
        keyboard_speed=mav_cfg.get("keyboard_speed", 0.6),
        source_system=mav_cfg.get("source_system", 255),
        source_component=mav_cfg.get("source_component", 190),
        key_bindings=mav_cfg.get("key_bindings", {}),
        motion_key_bindings=mav_cfg.get("motion_key_bindings"),
    )
    mavlink_mgr.start()

    # 6. Initialize AdminClient (R34)
    admin_client = AdminClient(
        event_bus=bus,
        rov_ip=net_cfg["rov_ip"],
        admin_port=net_cfg.get("admin_port", 14600),
        timeout_sec=admin_cfg.get("timeout_sec", 3.0),
        allowed_services=admin_cfg.get("allowed_services", []),
        key_bindings=admin_cfg.get("key_bindings", {}),
    )

    dispatch_sleep = 1.0 / input_cfg["poll_rate_hz"]

    try:
        while True:
            input_mgr.pump_window_events()
            bus.dispatch_pending()
            time.sleep(dispatch_sleep)
    except KeyboardInterrupt:
        logger.info("Shutdown signal received. Cleaning up...")
        mavlink_mgr.stop()
        input_mgr.stop()
        logger.info("Shutdown complete.")


if __name__ == "__main__":
    main()
