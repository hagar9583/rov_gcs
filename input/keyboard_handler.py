import pygame

from core.interfaces import IEventBus, IInputSource


class KeyboardHandler(IInputSource):
    def __init__(self, event_bus: IEventBus):
        self.bus = event_bus
        self._pressed_keys: set[str] = set()

    def initialize(self) -> None:
        # Pygame requires a display surface to capture KEYDOWN/KEYUP events
        if not pygame.display.get_surface():
            pygame.display.set_mode((200, 100))
            pygame.display.set_caption("ROV GCS Input Capture")

    def process_events(self, events: list[pygame.event.Event]) -> None:
        """Handle discrete KEYDOWN and KEYUP events from pygame."""
        for event in events:
            if event.type == pygame.KEYDOWN:
                key_name = pygame.key.name(event.key)
                self._pressed_keys.add(key_name)
                self.bus.publish("KEY_DOWN", {"key": key_name})

            elif event.type == pygame.KEYUP:
                key_name = pygame.key.name(event.key)
                self._pressed_keys.discard(key_name)
                self.bus.publish("KEY_UP", {"key": key_name})

    def poll(self) -> None:
        # Optional: publish currently held keys if needed, or rely on KEY_DOWN/KEY_UP
        pass

    def shutdown(self) -> None:
        self._pressed_keys.clear()
        if pygame.display.get_surface():
            pygame.display.quit()
