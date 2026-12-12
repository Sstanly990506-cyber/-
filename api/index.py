import sys
import time
from pathlib import Path

_started = time.perf_counter()

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api_server import app

_import_ms = (time.perf_counter() - _started) * 1000


@app.after_request
def startup_timing(response):
    response.headers.add('Server-Timing', f'process_import;dur={_import_ms:.1f}')
    return response
