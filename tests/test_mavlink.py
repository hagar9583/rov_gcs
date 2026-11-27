import time
from types import SimpleNamespace
from unittest.mock import MagicMock

from core.event_bus import EventBus
from mavlink.mavlink_manager import MavlinkManager


def _make_fake_heartbeat(sys_id=1, comp_id=1, veh_type=12, base_mode=81, custom_mode=19):
    msg = MagicMock()
    msg.get_type.return_value = "HEARTBEAT"
    msg.get_srcSystem.return_value = sys_id
    msg.get_srcComponent.return_value = comp_id
    msg.type = veh_type  # MAV_TYPE_SUBMARINE = 12 (not GCS = 6)
    msg.autopilot = 3
    msg.base_mode = base_mode
    msg.custom_mode = custom_mode
    msg.system_status = 3
    return msg


def test_r20_connection_and_heartbeat_timeout():
    bus = EventBus()
    events = []
    bus.subscribe("MAVLINK_CONNECTED", lambda d: events.append(("CONNECTED", d)))
    bus.subscribe("MAVLINK_DISCONNECTED", lambda d: events.append(("DISCONNECTED", d)))

    fake_master = MagicMock()
    # First recv returns a vehicle heartbeat; subsequent calls return None
    fake_master.recv_match.side_effect = [_make_fake_heartbeat()] + [None] * 200

    mgr = MavlinkManager(
        event_bus=bus,
        gcs_heartbeat_hz=10.0,
        heartbeat_timeout_sec=0.25,
        connection_factory=lambda *a, **kw: fake_master,
    )
    mgr.start()

    # Wait briefly for heartbeat to be processed
    time.sleep(0.05)
    bus.dispatch_pending()
    assert mgr.is_connected() is True
    assert events[0][0] == "CONNECTED"

    # Wait past the 0.25s timeout with no further heartbeats
    time.sleep(0.35)
    bus.dispatch_pending()
    assert mgr.is_connected() is False
    assert events[-1][0] == "DISCONNECTED"

    mgr.stop()
