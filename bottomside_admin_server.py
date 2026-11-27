import time

from admin.admin_server import BottomsideAdminServer
from core.config_loader import load_config
from core.logger import setup_logger


def main() -> None:
    config = load_config("config/config.json")
    log_cfg = config["logging"]
    net_cfg = config["network"]
    admin_cfg = config.get("admin", {})

    logger = setup_logger(log_cfg)
    server = BottomsideAdminServer(
        host=admin_cfg.get("bind_host", "0.0.0.0"),
        port=net_cfg.get("admin_port", 14600),
        allowed_services=admin_cfg.get("allowed_services", []),
        dry_run=admin_cfg.get("dry_run", True),
    )
    server.start()

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        logger.info("Shutting down Bottomside Admin Server...")
        server.stop()


if __name__ == "__main__":
    main()
