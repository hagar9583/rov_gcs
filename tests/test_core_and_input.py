import time

from core.config_loader import load_config
from core.event_bus import EventBus
from input.joystick_handler import JoystickHandler
from input.profile_manager import ProfileManager


def test_event_bus_pub_sub():
    bus = EventBus()
    received = []

    bus.subscribe("TEST_EVT", lambda data: received.append(data))
    bus.publish("TEST_EVT", {"msg": "hello"})
    assert received == []  # Nothing delivered until dispatch_pending()

    bus.dispatch_pending()
    assert received == [{"msg": "hello"}]


def test_deadzone_filtering_and_scaling():
    bus = EventBus()
    joy = JoystickHandler(bus, default_deadzone=0.1)

    # Inside dead-zone -> 0.0
    assert joy._apply_deadzone(0, 0.05) == 0.0
    assert joy._apply_deadzone(0, -0.09) == 0.0

    # At full deflection -> 1.0 / -1.0
    assert joy._apply_deadzone(0, 1.0) == 1.0
    assert joy._apply_deadzone(0, -1.0) == -1.0

    # Mid-range -> smoothly rescaled
    assert 0.4 < joy._apply_deadzone(0, 0.55) == 0.5


def test_profile_matching_and_live_reload(tmp_path):
    bus = EventBus()
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()

    profile_file = profiles_dir / "ps.json"
    profile_file.write_text(
        '{"profile_name": "PS Test", "controller_match": "USB Gamepad", "deadzone": 0.08, "axes": {"1": "surge"}, "buttons": {"0": "arm"}}',
        encoding="utf-8",
    )

    pm = ProfileManager(bus, profiles_dir=str(profiles_dir))
    pm.profiles_dir = profiles_dir
    pm.load_all_profiles()

    loaded = pm.select_profile_for_controller("USB Gamepad")
    assert loaded["profile_name"] == "PS Test"

    mapped = pm.map_joystick_state({"axes": {1: -0.5}, "buttons": {0: 1}, "hats": {}})
    assert mapped["axes"]["surge"] == -0.5
    assert mapped["buttons"]["arm"] == 1

    # Simulate editing file on disk for live reload (R8)
    time.sleep(0.05)
    profile_file.write_text(
        '{"profile_name": "PS Reloaded", "controller_match": "USB Gamepad", "deadzone": 0.12, "axes": {"1": "heave"}, "buttons": {"0": "arm"}}',
        encoding="utf-8",
    )
    reloaded = pm.check_live_reload()
    assert reloaded is not None
    assert reloaded["profile_name"] == "PS Reloaded"


def test_config_loader():
    cfg = load_config("config/config.json")
    assert "input" in cfg
    assert "logging" in cfg
    assert "network" in cfg
    assert cfg["input"]["poll_rate_hz"] > 0
