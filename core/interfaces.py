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


class IVehicleLink(ABC):
    """Contract for vehicle communication links (MAVLink, SITL, mock links)."""

    @abstractmethod
    def start(self) -> None:
        """Open the vehicle link and start background communication loops."""

    @abstractmethod
    def stop(self) -> None:
        """Gracefully stop background threads and close the connection."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if an active vehicle heartbeat is currently maintained."""
