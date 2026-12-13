"""Wake authenticated clients; data still flows through the scoped change feed."""
import os
import threading
import time
from api import storage

_condition = threading.Condition()
_generation = 0
_listener = None
_listening = threading.Event()


def enabled():
    return os.getenv('SANQING_SSE') == '1'


def _wake():
    global _generation
    with _condition:
        _generation += 1
        _condition.notify_all()


def notify(cur=None):
    if enabled():
        if cur is None:
            _wake()
        else:
            # Delivered by PostgreSQL only when the enclosing transaction commits.
            cur.execute("NOTIFY sanqing_change")


def _listen(url):
    try:
        with storage.connect(url, autocommit=True, connect_timeout=4) as conn:
            conn.execute('LISTEN sanqing_change')
            _listening.set()
            for _ in conn.notifies():
                _wake()
    except Exception:
        # The next stream retries. Clients keep their periodic catch-up.
        import logging
        logging.getLogger(__name__).warning('Realtime listener unavailable; using polling')

    finally:
        _listening.clear()


def stream(seconds=40):
    global _listener
    with _condition:
        seen = _generation
        if storage.DATABASE_URL and not (_listener and _listener.is_alive()):
            url = os.getenv('SANQING_LISTEN_URL') or storage.DATABASE_URL
            _listener = threading.Thread(target=_listen, args=(url,), daemon=True)
            _listener.start()
    end = time.monotonic() + seconds
    if storage.DATABASE_URL and not _listening.wait(timeout=4):
        return
    yield ': ready\n\n'
    while time.monotonic() < end:
        with _condition:
            changed = _condition.wait_for(lambda: seen != _generation,
                                          timeout=max(0, min(10, end-time.monotonic())))
            seen = _generation
        if storage.DATABASE_URL and not _listening.is_set():
            return
        yield 'data: changed\n\n' if changed else ': heartbeat\n\n'
