"""Works out which scheduled apps should be locked at the current time."""
from datetime import datetime

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _minutes(hhmm):
    try:
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return 0


def is_active(sched, now=None):
    """True if this schedule's time window covers 'now'. Windows that run past
    midnight (e.g. 22:00-02:00) are handled."""
    if not sched.get("enabled", True):
        return False
    now = now or datetime.now()
    start, end = _minutes(sched.get("start", "0:00")), _minutes(sched.get("end", "0:00"))
    minute = now.hour * 60 + now.minute
    days = sched.get("days", [])
    if start == end:
        return False  # an empty window locks nothing
    if start < end:
        return now.weekday() in days and start <= minute < end
    # Overnight window (e.g. 22:00-02:00): the evening part belongs to today, the
    # early-morning part to the day it started on (yesterday).
    if minute >= start:
        return now.weekday() in days
    if minute < end:
        return (now.weekday() - 1) % 7 in days
    return False


def active_locked_names(schedules, now=None):
    """The program names that scheduled rules are locking right now."""
    locked = set()
    for sched in schedules:
        if is_active(sched, now):
            locked.update(app["name"] for app in sched.get("apps", []))
    return locked


def describe(sched):
    """A short human description like "Mon-Fri 09:00-17:00"."""
    days = sorted(sched.get("days", []))
    if days == [0, 1, 2, 3, 4]:
        when = "Mon-Fri"
    elif days == [5, 6]:
        when = "Sat-Sun"
    elif len(days) == 7:
        when = "Every day"
    elif days:
        when = ", ".join(DAY_NAMES[d] for d in days)
    else:
        when = "No days"
    return f"{when}  {sched.get('start', '')}-{sched.get('end', '')}"
