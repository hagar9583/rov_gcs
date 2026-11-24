import time

from core.config_loader import load_config
from core.event_bus import EventBus
from core.logger import setup_logger
from input.input_manager import InputManager
from ui.console_monitor import ConsoleMonitor


def main() -> None:
    # 1. Load external configuration (R19)
    config = load_config("config/config.json")
    input_cfg = config["input"]
    log_cfg = config["logging"]

    # 2. Initialize console + rotating file logger (Section 1.2)
    logger = setup_logger(log_cfg)
    logger.info("Starting ROV Ground Control Station (Phase 1 Headless Skeleton)")

    # 3. Initialize EventBus & Headless Monitor (R15, R18)
    bus = EventBus()
    monitor = ConsoleMonitor(bus)
    monitor.register()

    # 4. Initialize InputManager with config values (R1–R5, R8, R14)
    input_mgr = InputManager(
        event_bus=bus,
        poll_rate_hz=input_cfg["poll_rate_hz"],
        default_deadzone=input_cfg["default_deadzone"],
        profiles_dir=input_cfg["profiles_dir"],
    )
    input_mgr.start()

    dispatch_sleep = 1.0 / input_cfg["poll_rate_hz"]

    try:
        while True:
            input_mgr.pump_window_events()
            bus.dispatch_pending()
            time.sleep(dispatch_sleep)
    except KeyboardInterrupt:
        logger.info("Shutdown signal received. Cleaning up...")
        input_mgr.stop()
        logger.info("Shutdown complete.")


if __name__ == "__main__":
    main()
