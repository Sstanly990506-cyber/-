"""Interpret business dates in Taiwan while preserving date-only inputs."""
import re
from datetime import date, datetime, timedelta, timezone

TAIPEI = timezone(timedelta(hours=8))
_OFFSET = re.compile(r'(?:Z|[+-]\d{2}:?\d{2})$', re.IGNORECASE)
_DAY = re.compile(r'^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?=$|[ T])')


def business_day(value):
    text = str(value or '').strip()
    try:
        if _OFFSET.search(text):
            timestamp = datetime.fromisoformat(text.removesuffix('z') + 'Z' if text.endswith('z') else text)
            if timestamp.tzinfo is not None:
                return timestamp.astimezone(TAIPEI).date()
        match = _DAY.match(text)
        if match:
            return date(*map(int, match.groups()))
    except (ValueError, OverflowError):
        pass
    return None
