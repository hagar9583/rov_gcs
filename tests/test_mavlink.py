import time
from unittest.mock import MagicMock

from pymavlink import mavutil

from core.event_bus import EventBus
from mavlink.mavlink_manager import MavlinkManager


def _make_fake_heartbeat(sys_id=1, comp_id=1, armed=False, custom_mode=19):
    base_mode = mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED
    if armed:
        base_mode |= mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED

    msg = MagicMock()
    msg.get_type.return_value = "HEARTBEAT"
    msg.get_srcSystem.return_value = sys_id
    msg.get_srcComponent.return_value = comp_id
    msg.type = mavutil.mavlink.MAV_TYPE_SUBMARINE
    msg.autopilot = mavutil.mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA
    msg.base_mode = base_mode
    msg.custom_mode = custom_mode
    msg.system_status = mavutil.mavlink.MAV_STATE_STANDBY
    return msg


def _make_command_ack(command_id, result=mavutil.mavlink.MAV_RESULT_ACCEPTED):
    msg = MagicMock()
    msg.get_type.return_value = "COMMAND_ACK"
    msg.command = command_id
    msg.result = result
    return msg


def test_r20_connection_and_heartbeat_timeout():
    bus = EventBus()
    events = []
    bus.subscribe("MAVLINK_CONNECTED", lambda d: events.append(("CONNECTED", d)))
    bus.subscribe("MAVLINK_DISCONNECTED", lambda d: events.append(("DISCONNECTED", d)))

    fake_master = MagicMock()
    fake_master.recv_match.side_effect = [_make_fake_heartbeat()] + [None] * 200

    mgr = MavlinkManager(
        event_bus=bus,
        gcs_heartbeat_hz=10.0,
        heartbeat_timeout_sec=0.25,
        connection_factory=lambda *a, **kw: fake_master,
    )
    mgr.start()

    time.sleep(0.05)
    bus.dispatch_pending()
    assert mgr.is_connected() is True
    assert events[0][0] == "CONNECTED"

    time.sleep(0.35)
    bus.dispatch_pending()
    assert mgr.is_connected() is False
    assert events[-1][0] == "DISCONNECTED"

    mgr.stop()


def test_r21_confirmed_arm_and_mode_change():
    bus = EventBus()
    arm_events = []
    mode_events = []
    bus.subscribe("ARM_STATE_CHANGED", arm_events.append)
    bus.subscribe("MODE_CHANGED", mode_events.append)

    fake_master = MagicMock()
    # Start connected via initial heartbeat
    fake_master.recv_match.side_effect = [_make_fake_heartbeat(armed=False, custom_mode=19)] + [None] * 500

    mgr = MavlinkManager(
        event_bus=bus,
        key_bindings={"r": "arm", "2": "mode_stabilize"},
        connection_factory=lambda *a, **kw: fake_master,
    )
    mgr.start()
    time.sleep(0.05)
    bus.dispatch_pending()

    # 1. Trigger ARM via keyboard event and simulate COMMAND_ACK
    bus.publish("KEY_DOWN", {"key": "r"})
    bus.dispatch_pending()
    fake_master.mav.command_long_send.assert_called_once()

    mgr._handle_incoming_message(
        _make_command_ack(mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM),
        "COMMAND_ACK",
    )
    bus.dispatch_pending()
    assert mgr.commands.is_armed is True
    assert arm_events[-1]["armed"] is True

    # 2. Trigger MODE change via keyboard event and simulate COMMAND_ACK
    bus.publish("KEY_DOWN", {"key": "2"})
    bus.dispatch_pending()
    fake_master.mav.set_mode_send.assert_called_once()

    mgr._handle_incoming_message(
        _make_command_ack(mavutil.mavlink.MAV_CMD_DO_SET_MODE),
        "COMMAND_ACK",
    )
    bus.dispatch_pending()
    assert mgr.commands.current_mode == "STABILIZE"
    assert mode_events[-1]["mode"] == "STABILIZE"

    mgr.stop()
