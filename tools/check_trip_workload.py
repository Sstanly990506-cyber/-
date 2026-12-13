"""Offline deterministic work and route-quality checks. No provider credentials needed."""
import math
import os
import random
import statistics
import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api import trip_optimizer


def measure(seed):
    rng = random.Random(seed)
    points = [(rng.randrange(100), rng.randrange(100)) for _ in range(17)]
    matrix = [[(math.dist(a,b), 0) for a in points] for b in points]
    stops = [dict(id=i, type='delivery', address=f'fixture-{i}') for i in range(1,17)]
    payload = {'factory': {'id':0, 'address':'fixture-0'}, 'stops':stops}
    remaining = list(range(1,17))
    current = 0
    greedy = 0
    while remaining:
        following = min(remaining, key=lambda i: matrix[current][i][0])
        greedy += matrix[current][following][0]
        current = following
        remaining.remove(current)
    greedy += matrix[current][0][0]
    with patch.dict(os.environ, GOOGLE_MAPS_API_KEY='fixture'), \
            patch.object(trip_optimizer, 'road_matrix', return_value=matrix) as provider:
        start = time.perf_counter()
        route = trip_optimizer.optimize_trip(payload)['bestRoute']
        elapsed = time.perf_counter() - start
        provider.assert_called_once()
    assert sorted(route['pointIds']) == [0, *range(17)]
    assert route['totalDurationSec'] <= greedy + 1e-9
    return 100 * (1 - route['totalDurationSec']/greedy), 1000 * elapsed


if __name__ == '__main__':
    gains, durations = zip(*(measure(seed) for seed in range(30)))
    print(f'Median simulated route reduction {statistics.median(gains):.2f}%')
    print(f'Median compute time {statistics.median(durations):.3f} ms')
    # Avoid timing gates on shared CI runners.
    assert statistics.median(gains) >= 5
