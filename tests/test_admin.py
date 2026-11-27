import time

from admin.admin_client import AdminClient
from admin.admin_server import BottomsideAdminServer
from core.event_bus import EventBus


def test_r33_r34_admin_status_and_whitelisted_service():
    bus = EventBus()
    responses = []
    errors = []
    bus.subscribe("ADMIN_RESPONSE", lambda d: responses.append(d))
    bus.subscribe("ADMIN_ERROR", lambda d: errors.append(d))

    executed_cmds = []

    def fake_runner(cmd):
        executed_cmds.append(cmd)
        if cmd[:2] == ["systemctl", "is-active"]:
            return 0, "active", ""
        return 0, "ok", ""

    server = BottomsideAdminServer(
        host="127.0.0.1",
        port=0,  # OS assigns a free ephemeral port
        allowed_services=["mavproxy", "video-stream"],
        dry_run=False,
        command_runner=fake_runner,
    )
    server.start()

    try:
        client = AdminClient(
            event_bus=bus,
            rov_ip="127.0.0.1",
            admin_port=server.bound_port,
            allowed_services=["mavproxy", "video-stream"],
            key_bindings={"i": "status", "m": "restart:mavproxy"},
        )

        # 1. Test status command via hotkey
        bus.publish("KEY_DOWN", {"key": "i"})
        bus.dispatch_pending()
        time.sleep(0.1)
        bus.dispatch_pending()

        assert len(responses) == 1
        assert responses[-1]["action"] == "status"
        assert responses[-1]["services"] == {"mavproxy": "active", "video-stream": "active"}

        # 2. Test whitelisted restart_service
        bus.publish("KEY_DOWN", {"key": "m"})
        bus.dispatch_pending()
        time.sleep(0.1)
        bus.dispatch_pending()

        assert len(responses) == 2
        assert responses[-1]["action"] == "restart_service"
        assert responses[-1]["service"] == "mavproxy"
        assert ["sudo", "systemctl", "restart", "mavproxy"] in executed_cmds

        # 3. Test non-whitelisted service is rejected
        client.request_restart_service("ssh")
        time.sleep(0.05)
        bus.dispatch_pending()
        assert len(errors) == 1
        assert "not in client whitelist" in errors[-1]["error"]

    finally:
        server.stop()


def test_r33_r34_reboot_and_power_off():
    bus = EventBus()
    responses = []
    bus.subscribe("ADMIN_RESPONSE", lambda d: responses.append(d))

    executed_cmds = []
    server = BottomsideAdminServer(
        host="127.0.0.1",
        port=0,
        allowed_services=["mavproxy"],
        dry_run=False,
        command_runner=lambda cmd: (executed_cmds.append(cmd) or (0, "ok", "")),
    )
    server.start()

    try:
        client = AdminClient(
            event_bus=bus,
            rov_ip="127.0.0.1",
            admin_port=server.bound_port,
        )

        client.request_reboot()
        time.sleep(0.1)
        bus.dispatch_pending()
        assert ["sudo", "reboot"] in executed_cmds

        client.request_power_off()
        time.sleep(0.1)
        bus.dispatch_pending()
        assert ["sudo", "shutdown", "-h", "now"] in executed_cmds
        assert len(responses) == 2

    finally:
        server.stop()
