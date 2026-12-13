#!/usr/bin/env python3
"""Read-only backup retention planner. Never contacts storage or deletes files."""
import argparse
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo('Asia/Taipei')
PATTERN = re.compile(r'sanqing-([0-9]{8}T[0-9]{6}Z)-[0-9a-f]{12}\.dump\.gpg')


def retention_plan(names, as_of):
    if as_of.tzinfo is None:
        raise ValueError('as_of must include a timezone')
    today = as_of.astimezone(TAIPEI).date()
    this_week = today - timedelta(days=today.weekday())
    this_month = today.year * 12 + today.month
    valid, untouched = [], []
    for name in sorted(set(names)):
        match = PATTERN.fullmatch(name)
        if match:
            try:
                instant = datetime.strptime(match[1], '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            except ValueError:
                instant = None
            if instant is not None and instant <= as_of:
                valid.append((instant, name))
                continue
        untouched.append(name)
    valid.sort(reverse=True)
    daily, weekly, monthly = set(), set(), set()
    keep, candidates = {}, []
    for instant, name in valid:
        day = instant.astimezone(TAIPEI).date()
        week = day - timedelta(days=day.weekday())
        month = day.year * 12 + day.month
        reasons = []
        if 0 <= (today - day).days < 30 and day not in daily:
            daily.add(day)
            reasons.append('daily')
        if 0 <= (this_week - week).days < 12 * 7 and week not in weekly:
            weekly.add(week)
            reasons.append('weekly')
        if 0 <= this_month - month < 12 and month not in monthly:
            monthly.add(month)
            reasons.append('monthly')
        if name == valid[0][1]:
            reasons.append('newest')
        if reasons:
            keep[name] = reasons
        else:
            candidates.append(name)
    return {
        'dryRun': True, 'timezone': 'Asia/Taipei',
        'asOf': as_of.isoformat(), 'keep': keep,
        'reviewCandidates': candidates, 'untouched': untouched,
        'warning': 'Names alone do not establish recoverability. Verify complete inventory and restore before any deletion.',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path, help='One backup basename per line; use a complete inventory')
    parser.add_argument('--as-of', help='ISO 8601 instant with timezone (defaults to current UTC)')
    args = parser.parse_args()
    instant = datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(timezone.utc)
    names = [line.strip() for line in args.manifest.read_text(encoding='utf-8').splitlines() if line.strip()]
    print(json.dumps(retention_plan(names, instant), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
