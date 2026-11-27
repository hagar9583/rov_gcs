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
    event_names = []
    bus.subscribe("MAVLINK_CONNECTED", lambda d: event_names.append("CONNECTED"))
    bus.subscribe("MAVLINK_DISCONNECTED", lambda d: event_names.append("DISCONNECTED"))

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
    assert "CONNECTED" in event_names

    time.sleep(0.35)
    bus.dispatch_pending()
    assert mgr.is_connected() is False
    assert "DISCONNECTED" in event_names

    mgr.stop()


def test_r21_confirmed_arm_and_mode_change():
    bus = EventBus()
    arm_states = []
    mode_names = []
    bus.subscribe("ARM_STATE_CHANGED", lambda d: arm_states.append(d["armed"]))
    bus.subscribe("MODE_CHANGED", lambda d: mode_names.append(d["mode"]))

    fake_master = MagicMock()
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
    assert True in arm_states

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
    assert "STABILIZE" in mode_names

    mgr.stop()


def test_r22_steady_4dof_manual_control():
    bus = EventBus()
    fake_master = MagicMock()
    fake_master.recv_match.side_effect = [_make_fake_heartbeat()] + [None] * 500

    mgr = MavlinkManager(
        event_bus=bus,
        control_rate_hz=50.0,
        keyboard_speed=0.5,
        connection_factory=lambda *a, **kw: fake_master,
    )
    mgr.start()
    time.sleep(0.05)
    bus.dispatch_pending()

    # Simulate controller axes (surge=0.8, yaw=-0.4) + holding 'space' (heave=+0.5)
    bus.publish(
        "MAPPED_INPUT",
        {"axes": {"surge": 0.8, "sway": 0.0, "heave": 0.0, "yaw": -0.4}, "buttons": {}},
    )
    bus.publish("KEY_DOWN", {"key": "space"})
    bus.dispatch_pending()

    time.sleep(0.06)
    assert fake_master.mav.manual_control_send.call_count >= 2

    # Check latest sent packet: x=800, y=0, z=750 (500 + 0.5*500), r=-400
    last_args = fake_master.mav.manual_control_send.call_args.args
    assert last_args == (1, 800, 0, 750, -400, 0)

    # Release 'space' -> z returns to 500 (neutral)
    bus.publish("KEY_UP", {"key": "space"})
    bus.dispatch_pending()
    time.sleep(0.05)
    last_args_released = fake_master.mav.manual_control_send.call_args.args
    assert last_args_released == (1, 800, 0, 500, -400, 0)

    mgr.stop()


def test_r23_telemetry_published_on_bus():
    bus = EventBus()
    telemetry_events = []
    bus.subscribe("TELEMETRY_UPDATED", lambda d: telemetry_events.append(d))

    fake_master = MagicMock()
    vfr_msg = MagicMock()
    vfr_msg.get_type.return_value = "VFR_HUD"
    vfr_msg.alt = -4.25  # 4.25m underwater

    fake_master.recv_match.side_effect = [
        _make_fake_heartbeat(armed=True, custom_mode=2),
        vfr_msg,
    ] + [None] * 200

    mgr = MavlinkManager(
        event_bus=bus,
        connection_factory=lambda *a, **kw: fake_master,
    )
    mgr.start()
    time.sleep(0.05)
    bus.dispatch_pending()
    mgr.stop()

    assert len(telemetry_events) >= 1
    latest = telemetry_events[-1]
    assert latest["armed"] is True
    assert latest["mode"] == "DEPTH_HOLD"
    assert latest["depth_m"] == 4.25
    assert latest["altitude_m"] == -4.25

def test_r24_failsafe_on_controller_disconnect():
    bus = EventBus()
    failsafe_events = []
    bus.subscribe("FAILSAFE_TRIGGERED", lambda d: failsafe_events.append(d))

    fake_master = MagicMock()
    fake_master.recv_match.side_effect = [_make_fake_heartbeat()] + [None] * 500

    mgr = MavlinkManager(
        event_bus=bus,
        control_rate_hz=20.0,
        connection_factory=lambda *a, **kw: fake_master,
    )
    mgr.start()
    time.sleep(0.05)
    bus.dispatch_pending()

    # Drive ROV forward with joystick
    bus.publish(
        "MAPPED_INPUT",
        {"axes": {"surge": 0.9, "sway": 0.4, "heave": -0.5, "yaw": 0.3}, "buttons": {}},
    )
    bus.dispatch_pending()
    assert mgr.motion.get_manual_control_values() == (900, 400, 250, 300, 0)

    # Unplug controller with no keyboard input -> failsafe triggers & sends neutral immediately
    bus.publish("CONTROLLER_DISCONNECTED", {"name": "USB Gamepad", "reason": "Device unplugged"})
    bus.dispatch_pending()

    assert mgr.motion.get_manual_control_values() == (0, 0, 500, 0, 0)
    assert len(failsafe_events) == 1
    assert failsafe_events[0]["neutral_sent"] is True
    assert fake_master.mav.manual_control_send.call_args.args == (1, 0, 0, 500, 0, 0)

    mgr.stop()


def test_r24_failsafe_on_mavlink_link_drop():
    bus = EventBus()
    failsafe_events = []
    bus.subscribe("FAILSAFE_TRIGGERED", lambda d: failsafe_events.append(d))

    fake_master = MagicMock()
    fake_master.recv_match.side_effect = [_make_fake_heartbeat()] + [None] * 500

    mgr = MavlinkManager(
        event_bus=bus,
        gcs_heartbeat_hz=10.0,
        heartbeat_timeout_sec=0.2,
        connection_factory=lambda *a, **kw: fake_master,
    )
    mgr.start()
    time.sleep(0.05)
    bus.dispatch_pending()

    # Hold 'w' key for surge
    bus.publish("KEY_DOWN", {"key": "w"})
    bus.dispatch_pending()
    assert mgr.motion.get_manual_control_values()[0] > 0

    # Wait for heartbeat timeout -> link loss triggers failsafe & zeroes controls
    time.sleep(0.3)
    bus.dispatch_pending()

    assert mgr.is_connected() is False
    assert mgr.motion.get_manual_control_values() == (0, 0, 500, 0, 0)
    assert any("MAVLink link lost" in e["reason"] for e in failsafe_events)

    mgr.stop()
