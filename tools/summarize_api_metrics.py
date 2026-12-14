"""Summarize exported API_METRIC events from a bounded local log window.

No network access, deployment or database operations. Never echoes raw log lines.
"""
import argparse
import json
import math
import re
import sys

MARKER = 'API_METRIC '
OPERATION = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,79}\Z')
MAX_EVENTS = 100_000
MAX_LINE = 65_536


def parse_event(line):
    if len(line) > MAX_LINE or MARKER not in line:
        return None
    try:
        event = json.loads(line.split(MARKER, 1)[1].strip())
        if not isinstance(event, dict) or event.get('event') != 'api_service_result':
            return None
        operation = event.get('operation')
        status, duration = event.get('status'), event.get('duration_ms')
        if (not isinstance(operation, str) or not OPERATION.fullmatch(operation)
                or type(status) is not int or not 100 <= status <= 599
                or type(duration) not in (int, float) or not 0 <= duration <= 86_400_000):
            return None
        return operation, status, float(duration)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None


def stats(events):
    count = len(events)
    errors = sum(status >= 500 for status, _ in events)
    durations = sorted(duration for _, duration in events)
    return {
        'requests': count,
        'errors5xx': errors,
        'errorRate': round(errors / count, 6) if count else None,
        'p95Ms': durations[math.ceil(count * .95) - 1] if count else None,
    }


def summarize(lines):
    groups = {}
    all_events = []
    rejected = 0
    for line in lines:
        if MARKER not in line:
            continue
        event = parse_event(line)
        if event is None:
            rejected += 1
            continue
        if len(all_events) >= MAX_EVENTS:
            raise ValueError('metric window exceeds 100000 valid events; split the input window')
        operation, status, duration = event
        entry = (status, duration)
        all_events.append(entry)
        groups.setdefault(operation, []).append(entry)
    return {
        'scope': 'exported service-wrapper events only',
        'overall': stats(all_events),
        'operations': {name: stats(events) for name, events in sorted(groups.items())},
        'rejectedMetricLines': rejected,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', nargs='?', help='UTF-8 exported log; omit for stdin')
    args = parser.parse_args()
    try:
        if args.log:
            with open(args.log, encoding='utf-8', errors='replace') as stream:
                result = summarize(stream)
        else:
            result = summarize(sys.stdin)
    except (OSError, ValueError):
        print('Unable to summarize metrics; check input file and window size.', file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result['overall']['requests'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
