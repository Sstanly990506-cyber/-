"""Read-only retention report from rclone lsf --files-only output."""
import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

PATTERN = re.compile(r"sanqing-(\d{8}T\d{6}Z)-[a-f0-9]{12}\.dump\.gpg\Z")


def classify(names, now):
    taipei = ZoneInfo("Asia/Taipei")
    today = now.astimezone(taipei).date()
    archives, ignored = [], []
    for name in set(names):
        match = PATTERN.fullmatch(name)
        try:
            if not match:
                raise ValueError
            stamp = datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            if stamp > now:
                raise ValueError
        except ValueError:
            ignored.append(name)
            continue
        archives.append((stamp, name))
    seen_week, seen_month = set(), set()
    keep, candidates = [], []
    for index, (stamp, name) in enumerate(sorted(archives, reverse=True)):
        day = stamp.astimezone(taipei).date()
        week = day - timedelta(days=day.weekday())
        current_week = today - timedelta(days=today.weekday())
        month = day.year * 12 + day.month
        current_month = today.year * 12 + today.month
        weekly = (current_week - week).days < 8 * 7 and week not in seen_week
        monthly = current_month - month < 12 and month not in seen_month
        if weekly:
            seen_week.add(week)
        if monthly:
            seen_month.add(month)
        # Keep all recent copies, plus newest in each retained week/month.
        if index == 0 or (today - day).days < 14 or weekly or monthly:
            keep.append(name)
        else:
            candidates.append(name)
    return keep, candidates, sorted(ignored)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    keep, candidates, ignored = classify(sys.stdin.read().splitlines(), datetime.now(timezone.utc))
    for label, names in (("KEEP", keep), ("REVIEW", candidates), ("IGNORE", ignored)):
        for name in names:
            print(label, repr(name))


if __name__ == "__main__":
    main()
