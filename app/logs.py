import collections
import logging
import threading
from datetime import datetime


class RingBufferHandler(logging.Handler):
    def __init__(self, capacity: int = 5000):
        super().__init__()
        self._records: collections.deque = collections.deque(maxlen=capacity)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        entry = {
            "time": datetime.fromtimestamp(record.created).isoformat(timespec="seconds"),
            "level": record.levelname,
            "message": record.getMessage(),
        }
        with self._lock:
            self._records.append(entry)

    def tail(self, lines: int = 200) -> list[dict]:
        with self._lock:
            return list(self._records)[-lines:]

    def clear(self) -> None:
        with self._lock:
            self._records.clear()


buffer = RingBufferHandler()
logger = logging.getLogger("stadium")


def setup_logging() -> None:
    if buffer not in logger.handlers:
        logger.setLevel(logging.INFO)
        logger.addHandler(buffer)
