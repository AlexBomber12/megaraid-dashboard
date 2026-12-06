"""Share the fixed controller log read between the web and collector threads."""

from threading import Lock
from time import monotonic

from megaraid_dashboard.storcli.event_log import ControllerEvent, read_event_log
from megaraid_dashboard.storcli.exceptions import StorcliError


class ControllerLogReader:
    def __init__(self) -> None:
        self._lock = Lock()
        self._expires = 0.0
        self._key: tuple[str, bool] | None = None
        self._serial: str | None = None
        self._result: tuple[ControllerEvent, ...] | str = ()

    def read(
        self, binary_path: str, *, use_sudo: bool, serial: str | None = None
    ) -> tuple[ControllerEvent, ...]:
        with self._lock:
            key = (binary_path, use_sudo)
            replaced = serial is not None and self._serial not in (None, serial)
            if serial is not None:
                self._serial = serial
            if replaced or key != self._key or monotonic() >= self._expires:
                try:
                    self._result = tuple(read_event_log(binary_path, use_sudo=use_sudo))
                except StorcliError as exc:
                    self._result = str(exc)
                self._expires = monotonic() + 25
                self._key = key
            if isinstance(self._result, str):
                raise StorcliError(self._result)
            return self._result
