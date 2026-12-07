"""
COGNIQ - datetime utility

THE BUG THIS FIXES (worth understanding for your report/viva):
    Every datetime stored in this app is naive UTC (`datetime.utcnow()`, no
    tzinfo attached). When such a value is serialized to JSON, Python's
    isoformat() produces a string with NO timezone marker at all, e.g.
    "2026-09-16T09:00:00".

    JavaScript's `new Date(...)` treats an ISO string that has a 'T' but no
    timezone offset as LOCAL time, not UTC - this is a real, well-known
    inconsistency in the ECMAScript Date parsing spec, not a browser bug.
    So a student in IST (UTC+5:30) reading "2026-09-16T09:00:00" from the API
    gets a Date object for 9:00am IST, when the server meant 9:00am UTC
    (2:30pm IST) - a 5.5-hour error that scales with whatever the viewer's
    UTC offset happens to be. This is what caused exams to appear open,
    closed, or counting down incorrectly depending on the browser's timezone.

    Fix: every datetime this API sends to the frontend must carry an explicit
    'Z' (UTC) suffix. Use utc_iso() everywhere instead of bare .isoformat().
"""
from datetime import datetime, timezone


def utc_iso(dt: datetime) -> str:
    """
    Serializes a datetime as an unambiguous UTC ISO-8601 string.

    Values already tz-aware are converted to UTC first (defensive - nothing
    in this codebase currently stores tz-aware datetimes, but this keeps the
    function correct if that ever changes). Naive values are ASSUMED to
    already be UTC, which holds everywhere in this app since every write
    path uses datetime.utcnow().
    """
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat() + "Z"
