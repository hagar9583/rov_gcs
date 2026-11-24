from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any


class IEventBus(ABC):
    """Contract for inter-module and inter-thread communication."""

    @abstractmethod
    def subscribe(self, event_type: str, callback: Callable[[Any], None]) -> None:
        """Register a callback function for a given event type."""

    @abstractmethod
    def publish(self, event_type: str, data: Any = None) -> None:
        """Safely publish an event with optional payload data."""

    @abstractmethod
    def dispatch_pending(self) -> None:
        """Process queued events and notify subscribers."""


class IInputSource(ABC):
    """Contract for any input device (Joystick, Keyboard, etc.)."""

    @abstractmethod
    def initialize(self) -> None:
        pass

    @abstractmethod
    def poll(self) -> None:
        pass

    @abstractmethod
    def shutdown(self) -> None:
        pass
