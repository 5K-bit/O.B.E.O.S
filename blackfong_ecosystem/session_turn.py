"""Cross-process admission for one active conversational turn per session."""
from contextlib import contextmanager
from hashlib import sha256
import time

from .cancellation import raise_if_cancelled
from .config import paths
from .earth.lease import RuntimeLease


class SessionBusy(RuntimeError):
    pass


@contextmanager
def session_turn(session_id, wait_seconds=0.0):
    """Hold the session for one turn, waiting up to ``wait_seconds`` for the current turn to finish."""
    key = sha256(str(session_id).encode("utf-8")).hexdigest()
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            lease = RuntimeLease(paths.data_root / "chat-turns" / key)
            break
        except RuntimeError as exc:
            if time.monotonic() >= deadline:
                raise SessionBusy(
                    "This session already has a pending turn; wait or cancel it before sending again."
                ) from exc
            raise_if_cancelled()
            time.sleep(0.1)
    try:
        yield
    finally:
        lease.close()
