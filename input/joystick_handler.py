import threading

import pygame

from core.interfaces import IEventBus, IInputSource


class JoystickHandler(IInputSource):
    def __init__(
        self,
        event_bus: IEventBus,
        default_deadzone: float = 0.1,
        axis_deadzones: dict[int, float] | None = None,
    ):
        self.bus = event_bus
        self.default_deadzone = default_deadzone
        self.axis_deadzones = axis_deadzones or {}
        self.joystick: pygame.joystick.JoystickType | None = None
        self._lock = threading.Lock()

    def set_deadzone(
        self, default_deadzone: float, axis_deadzones: dict[int, float] | None = None
    ) -> None:
        """Allow live updates to dead-zones from config or controller profiles."""
        with self._lock:
            self.default_deadzone = default_deadzone
            if axis_deadzones is not None:
                self.axis_deadzones = axis_deadzones

    def _apply_deadzone(self, axis_index: int, raw_value: float) -> float:
        """Zero out values inside the dead-zone and smoothly rescale the rest to [-1.0, 1.0]."""
        dz = self.axis_deadzones.get(axis_index, self.default_deadzone)

        if dz <= 0.0:
            return round(raw_value, 3)

        if abs(raw_value) < dz:
            return 0.0

        # Smoothly rescale from [dz, 1.0] -> [0.0, 1.0]
        sign = 1.0 if raw_value > 0 else -1.0
        scaled = (abs(raw_value) - dz) / (1.0 - dz)
        clamped = min(max(sign * scaled, -1.0), 1.0)
        return round(clamped, 3)

    def initialize(self) -> None:
        pygame.joystick.init()
        if pygame.joystick.get_count() > 0:
            self._connect_device(0)

    def _connect_device(self, device_index: int) -> None:
        """Safely initialize a newly connected controller and notify operator."""
        with self._lock:
            if self.joystick is not None:
                return  # Already tracking an active controller

            try:
                joy = pygame.joystick.Joystick(device_index)
                joy.init()
                self.joystick = joy
                self.bus.publish(
                    "CONTROLLER_CONNECTED",
                    {"name": joy.get_name(), "instance_id": joy.get_instance_id()},
                )
            except pygame.error as err:
                self.joystick = None
                self.bus.publish("CONTROLLER_ERROR", {"error": str(err)})

    def _disconnect_device(self, instance_id: int) -> None:
        """Safely release a disconnected controller and notify operator."""
        with self._lock:
            if self.joystick is None:
                return

            try:
                current_id = self.joystick.get_instance_id()
            except pygame.error:
                current_id = instance_id

            if current_id == instance_id:
                name = "Unknown Controller"
                try:
                    name = self.joystick.get_name()
                    self.joystick.quit()
                except pygame.error:
                    pass
                finally:
                    self.joystick = None

                self.bus.publish(
                    "CONTROLLER_DISCONNECTED",
                    {"name": name, "reason": "Device unplugged"},
                )

    def process_events(self, events: list[pygame.event.Event]) -> None:
        """Handle hot-plug events from pygame's event queue."""
        for event in events:
            if event.type == pygame.JOYDEVICEADDED:
                self._connect_device(event.device_index)
            elif event.type == pygame.JOYDEVICEREMOVED:
                self._disconnect_device(event.instance_id)

    def poll(self) -> None:
        """Safely read axes (with dead-zones), buttons, and hats without crashing if unplugged mid-read."""
        with self._lock:
            if self.joystick is None:
                return

            try:
                axes = {
                    i: self._apply_deadzone(i, self.joystick.get_axis(i))
                    for i in range(self.joystick.get_numaxes())
                }
                buttons = {
                    i: self.joystick.get_button(i)
                    for i in range(self.joystick.get_numbuttons())
                }
                hats = {
                    i: self.joystick.get_hat(i)
                    for i in range(self.joystick.get_numhats())
                }
            except pygame.error:
                # Hardware disconnected mid-read; JOYDEVICEREMOVED will handle cleanup
                return

        self.bus.publish(
            "JOYSTICK_STATE",
            {"axes": axes, "buttons": buttons, "hats": hats},
        )

    def shutdown(self) -> None:
        with self._lock:
            if self.joystick:
                try:
                    self.joystick.quit()
                except pygame.error:
                    pass
                self.joystick = None
        pygame.joystick.quit()
