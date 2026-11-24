import threading
import time

import pygame

from core.interfaces import IEventBus
from input.joystick_handler import JoystickHandler
from input.keyboard_handler import KeyboardHandler
from input.profile_manager import ProfileManager


class InputManager:
    """Coordinates input threads, device handlers, and live controller profiles."""

    def __init__(
        self,
        event_bus: IEventBus,
        poll_rate_hz: int = 50,
        default_deadzone: float = 0.1,
        profiles_dir: str = "profiles",
    ):
        self.bus = event_bus
        self.poll_rate_hz = poll_rate_hz
        self.period = 1.0 / poll_rate_hz

        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run_joystick_loop, name="InputPollingThread", daemon=True
        )

        self.joystick = JoystickHandler(self.bus, default_deadzone=default_deadzone)
        self.keyboard = KeyboardHandler(self.bus)
        self.profiles = ProfileManager(self.bus, profiles_dir=profiles_dir)

        self.bus.subscribe("CONTROLLER_CONNECTED", self._on_controller_connected)
        self.bus.subscribe("JOYSTICK_STATE", self._on_raw_joystick_state)

    def _on_controller_connected(self, data: dict) -> None:
        profile = self.profiles.select_profile_for_controller(data["name"])
        if "deadzone" in profile:
            self.joystick.set_deadzone(profile["deadzone"])

    def _on_raw_joystick_state(self, raw_data: dict) -> None:
        mapped = self.profiles.map_joystick_state(raw_data)
        self.bus.publish("MAPPED_INPUT", mapped)

    def start(self) -> None:
        pygame.init()
        self.keyboard.initialize()
        self.joystick.initialize()
        self._thread.start()

    def pump_window_events(self) -> None:
        events = pygame.event.get()
        self.keyboard.process_events(events)
        self.joystick.process_events(events)

        reloaded = self.profiles.check_live_reload()
        if reloaded and "deadzone" in reloaded:
            self.joystick.set_deadzone(reloaded["deadzone"])

    def stop(self) -> None:
        self._stop_event.set()
        self._thread.join(timeout=2.0)
        self.joystick.shutdown()
        self.keyboard.shutdown()
        pygame.quit()

    def _run_joystick_loop(self) -> None:
        while not self._stop_event.is_set():
            start_time = time.perf_counter()
            self.joystick.poll()

            elapsed = time.perf_counter() - start_time
            sleep_time = self.period - elapsed
            if sleep_time > 0:
                self._stop_event.wait(sleep_time)
