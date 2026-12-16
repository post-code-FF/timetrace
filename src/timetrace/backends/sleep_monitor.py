import time
from typing import Callable, Protocol


class SleepDBusConnector(Protocol):
    def subscribe_prepare_for_sleep(self, callback: Callable[[bool], None]) -> None: ...
    def unsubscribe(self) -> None: ...


class SleepBackend(Protocol):
    def start(self, on_sleep: Callable[[int], None], on_wake: Callable[[int], None]) -> None: ...
    def stop(self) -> None: ...


class NullSleepMonitor:
    def start(self, on_sleep: Callable[[int], None], on_wake: Callable[[int], None]) -> None:
        pass

    def stop(self) -> None:
        pass


class SleepMonitor:
    def __init__(self, connector: SleepDBusConnector | None = None) -> None:
        if connector is None:
            from .session_bus import SleepConnector
            connector = SleepConnector()
        self._connector = connector

    def start(self, on_sleep: Callable[[int], None], on_wake: Callable[[int], None]) -> None:
        def handle(start: bool) -> None:
            ts = int(time.time() * 1000)
            if start:
                on_sleep(ts)
            else:
                on_wake(ts)

        self._connector.subscribe_prepare_for_sleep(handle)

    def stop(self) -> None:
        self._connector.unsubscribe()
