import queue
import threading
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from core.interfaces import IEventBus


class EventBus(IEventBus):
    def __init__(self):
        self._queue: queue.Queue = queue.Queue()
        self._subscribers: dict[str, list[Callable[[Any], None]]] = defaultdict(list)
        self._lock = threading.Lock()

    def subscribe(self, event_type: str, callback: Callable[[Any], None]) -> None:
        with self._lock:
            if callback not in self._subscribers[event_type]:
                self._subscribers[event_type].append(callback)

    def publish(self, event_type: str, data: Any = None) -> None:
        self._queue.put((event_type, data))

    def dispatch_pending(self) -> None:
        while not self._queue.empty():
            try:
                event_type, data = self._queue.get_nowait()
            except queue.Empty:
                break

            with self._lock:
                callbacks = list(self._subscribers.get(event_type, []))

            for callback in callbacks:
                callback(data)
