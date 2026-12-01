"""Validated schedule triggers and deterministic English/Hebrew draft interpretation."""

from datetime import UTC, date, datetime, time, timedelta
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_EVENT = re.compile(r"[a-z](?:[a-z0-9_.-]{0,78}[a-z0-9])?")
_ZONE = re.compile(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*")
_RFC3339 = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]"
    r"(?::[0-5][0-9](?:\.[0-9]{1,6})?)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
_CLOCK = r"(?P<clock>[0-9]{1,2}(?::[0-9]{2})?(?:\s*[ap]\.?m\.?)?)(?=$|[\s,;.!?]|:(?![0-9]))"
_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3, "שישי": 4, "שבת": 5, "ראשון": 6,
}
_EN_DAYS = "|".join(key for key in _WEEKDAYS if key.isascii())
_HE_DAYS = "|".join(key for key in _WEEKDAYS if not key.isascii())
_HOUR = 3600
_DAY = 24 * _HOUR
_DURATION_UNITS = {
    "s": 1, "sec": 1, "second": 1, "minute": 60, "min": 60,
    "hour": _HOUR, "hr": _HOUR, "day": _DAY, "week": 7 * _DAY,
    "שניה": 1, "שנייה": 1, "שניות": 1, "דקה": 60, "דקות": 60,
    "שעה": _HOUR, "שעות": _HOUR, "יום": _DAY, "ימים": _DAY,
    "שבוע": 7 * _DAY, "שבועות": 7 * _DAY,
}
_DURATION = (r"(?P<count>[0-9]{1,8})\s+"
             r"(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?"
             r"|שניה|שנייה|שניות|דקה|דקות|שעה|שעות|יום|ימים|שבוע|שבועות)(?!\w)")


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None or not 1970 <= value.year <= 9997:
        raise ValueError("Use an offset-aware timestamp between 1970 and 9997")
    normalized = value.astimezone(UTC)
    if not 1970 <= normalized.year <= 9997:
        raise ValueError("Timestamp falls outside the supported UTC range")
    return normalized


def stamp(value):
    return _utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def instant(value):
    if not isinstance(value, str) or not _RFC3339.fullmatch(value):
        raise ValueError("Use an RFC 3339 timestamp with an explicit UTC offset")
    return _utc(datetime.fromisoformat(value))


def _zone(value):
    if (not isinstance(value, str) or len(value) > 96 or not _ZONE.fullmatch(value)
            or value in {"localtime", "posixrules"} or value.startswith(("posix/", "right/"))):
        raise ValueError("Use a named IANA time zone")
    try:
        return ZoneInfo(value)
    except ZoneInfoNotFoundError:
        raise ValueError("Unknown IANA time zone") from None


def _exact(raw, required, optional=()):
    fields = set(raw)
    if not set(required) <= fields <= set(required) | set(optional):
        raise ValueError("Trigger fields do not match its type")


def validate_trigger(raw):
    """Return canonical fields suitable for review, hashing and persistence."""
    if type(raw) is not dict:
        raise ValueError("Provide a schedule trigger")
    kind = raw.get("kind")
    if kind == "once":
        _exact(raw, ("kind", "at"))
        return {"kind": kind, "at": stamp(instant(raw["at"]))}
    if kind == "interval":
        _exact(raw, ("kind", "seconds", "anchor"))
        seconds = raw["seconds"]
        if type(seconds) is not int or not 5 <= seconds <= 366 * _DAY:
            raise ValueError("Use an interval between five seconds and 366 days")
        return {"kind": kind, "seconds": seconds, "anchor": stamp(instant(raw["anchor"]))}
    if kind == "calendar":
        _exact(raw, ("kind", "timezone", "time"), ("weekdays", "day"))
        timezone = _zone(raw["timezone"]).key
        clock = raw["time"]
        if not isinstance(clock, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", clock):
            raise ValueError("Use a 24-hour clock in HH:MM form")
        time.fromisoformat(clock)
        day = raw.get("day")
        weekdays = raw.get("weekdays")
        if day is not None:
            if type(day) is not int or not 1 <= day <= 31 or weekdays not in (None, []):
                raise ValueError("Monthly triggers require a day from 1 to 31 and no weekdays")
            weekdays = []
        else:
            weekdays = list(range(7)) if weekdays is None else weekdays
            if (type(weekdays) is not list or not 1 <= len(weekdays) <= 7
                    or any(type(value) is not int or not 0 <= value <= 6 for value in weekdays)
                    or len(weekdays) != len(set(weekdays))):
                raise ValueError("Calendar weekdays are distinct integers from Monday 0 to Sunday 6")
        return {"kind": kind, "timezone": timezone, "time": clock, "weekdays": sorted(weekdays), "day": day}
    if kind == "event":
        _exact(raw, ("kind", "event"))
        event = raw["event"]
        if not isinstance(event, str) or not _EVENT.fullmatch(event):
            raise ValueError("Use a standard event identifier such as service.failed")
        return {"kind": kind, "event": event}
    raise ValueError("Unsupported schedule trigger")


def _wall_instant(zone, day, clock):
    """Skip nonexistent wall times and choose the first instant for a repeated hour."""
    wall = datetime.combine(day, clock)
    options = []
    for fold in (0, 1):
        utc = wall.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if utc.astimezone(zone).replace(tzinfo=None) == wall:
            options.append(utc)
    return min(options, default=None)


def _calendar(trigger, boundary, direction):
    zone = _zone(trigger["timezone"])
    clock = time.fromisoformat(trigger["time"])
    local_day = boundary.astimezone(zone).date()
    # Start on the boundary's local date. Nearby dates can straddle UTC calendar days.
    for offset in range(400):
        candidate_day = local_day + timedelta(days=direction * offset)
        if trigger["day"] is not None:
            matches = candidate_day.day == trigger["day"]
        else:
            matches = candidate_day.weekday() in trigger["weekdays"]
        if matches:
            occurrence = _wall_instant(zone, candidate_day, clock)
            if occurrence is not None and (occurrence > boundary if direction > 0 else occurrence <= boundary):
                return occurrence if 1970 <= occurrence.year <= 9997 else None
    return None


def next_occurrence(trigger, after):
    """Find the first UTC occurrence strictly after the supplied cursor."""
    after = _utc(after)
    trigger = validate_trigger(trigger)
    kind = trigger["kind"]
    if kind == "once":
        at = instant(trigger["at"])
        return at if at > after else None
    if kind == "interval":
        anchor = instant(trigger["anchor"])
        stride = timedelta(seconds=trigger["seconds"])
        occurrence = anchor if after < anchor else anchor + ((after - anchor) // stride + 1) * stride
        return occurrence if occurrence.year <= 9997 else None
    if kind == "calendar":
        return _calendar(trigger, after, 1)
    return None


def latest_occurrence(trigger, after, through):
    """Find the last occurrence in (after, through] without enumerating missed runs."""
    after, through = _utc(after), _utc(through)
    if after >= through:
        return None
    trigger = validate_trigger(trigger)
    kind = trigger["kind"]
    if kind == "once":
        occurrence = instant(trigger["at"])
    elif kind == "interval":
        anchor = instant(trigger["anchor"])
        if through < anchor:
            return None
        stride = timedelta(seconds=trigger["seconds"])
        occurrence = anchor + ((through - anchor) // stride) * stride
    elif kind == "calendar":
        occurrence = _calendar(trigger, through, -1)
    else:
        return None
    return occurrence if occurrence is not None and after < occurrence <= through else None


def describe(trigger):
    value = validate_trigger(trigger)
    kind = value["kind"]
    if kind == "once":
        return "Once at " + value["at"]
    if kind == "event":
        return "When an approved event named " + value["event"] + " arrives"
    if kind == "interval":
        seconds = value["seconds"]
        for width, unit in ((7 * _DAY, "week"), (_DAY, "day"), (_HOUR, "hour"), (60, "minute"), (1, "second")):
            if seconds % width == 0:
                count = seconds // width
                return f"Every {count} {unit}{'s' if count != 1 else ''}, starting {value['anchor']}"
    if value["day"] is not None:
        frequency = f"On day {value['day']} of each month that has that date"
    elif len(value["weekdays"]) == 7:
        frequency = "Every day"
    else:
        english = tuple(key.title() for key in _WEEKDAYS if key.isascii())
        frequency = "Every " + ", ".join(english[index] for index in value["weekdays"])
    return (f"{frequency} at {value['time']} in {value['timezone']}. "
            "Skip missing local times and use the first occurrence of repeated times.")


def _clock(value):
    if value is None:
        return None
    match = re.fullmatch(r"([0-9]{1,2})(?::([0-9]{2}))?(?:\s*([ap])\.?m\.?)?", value.lower())
    hour, minute = int(match[1]), int(match[2] or 0)
    if match[3]:
        if not 1 <= hour <= 12:
            raise ValueError("Use a 12-hour time with AM or PM")
        hour = hour % 12 + (12 if match[3] == "p" else 0)
    return time(hour, minute)


def _duration(match):
    unit = match["unit"].lower()
    return int(match["count"]) * _DURATION_UNITS.get(unit, _DURATION_UNITS.get(unit.removesuffix("s"), 0))


def _bound(body, match):
    return body[match.end():].lstrip(" \t\r\n,:;–—-.")


def _dated(kind, raw_day, local, clock, zone):
    if raw_day:
        day = date.fromisoformat(raw_day)
    elif kind.lower() in {"tomorrow", "מחר"}:
        day = local.date() + timedelta(days=1)
    else:
        day = local.date()
    candidate = _wall_instant(zone, day, clock)
    if candidate is None:
        raise ValueError("That local time does not exist because of a clock change")
    if candidate <= local.astimezone(UTC):
        raise ValueError("A one-time schedule must be in the future")
    return {"kind": "once", "at": stamp(candidate)}


def interpret(text, timezone="UTC", now=None):
    """Interpret a supported schedule prefix as a draft without authorizing the remaining task."""
    if not isinstance(text, str) or not 1 <= len(text.encode("utf-8")) <= 4800 or "\0" in text:
        raise ValueError("Provide a bounded schedule description")
    zone = _zone(timezone)
    now = _utc(datetime.now(UTC) if now is None else now)
    local = now.astimezone(zone)
    body = text.strip()

    def review(trigger, match):
        trigger = validate_trigger(trigger)
        prompt = _bound(body, match)
        if trigger["kind"] == "calendar" and re.match(r"^(?:at|בשעה)(?!\w)", prompt, re.I):
            raise ValueError("Enter the requested calendar time as HH:MM")
        return {"trigger": trigger, "prompt": prompt, "interpretation": describe(trigger)}

    match = re.match(rf"^(?:once\s+)?(?:at\s+)?(?P<at>{_RFC3339.pattern})(?![\w:+-])", body, re.I)
    if match:
        at = instant(match["at"])
        if at <= now:
            raise ValueError("A one-time schedule must be in the future")
        return review({"kind": "once", "at": stamp(at)}, match)

    match = re.match(rf"^(?:(?:on\s+|בתאריך\s+)(?P<date>[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})"
                     rf"|(?P<dateword>today|tomorrow|היום|מחר))\s+(?:at|בשעה)\s+{_CLOCK}", body, re.I)
    if match:
        trigger = _dated(match["dateword"] or "", match["date"], local, _clock(match["clock"]), zone)
        return review(trigger, match)

    match = re.match(rf"^(?P<mode>every|in|כל|מדי|בעוד|אחת\s+ל[-־]?)\s*{_DURATION}", body, re.I)
    if match:
        seconds = _duration(match)
        if not 1 <= seconds <= 366 * _DAY:
            raise ValueError("Use a duration from one second to 366 days")
        at = stamp(now + timedelta(seconds=seconds))
        if match["mode"].lower() in {"in", "בעוד"}:
            return review({"kind": "once", "at": at}, match)
        return review({"kind": "interval", "seconds": seconds, "anchor": at}, match)

    match = re.match(rf"^(?:when\s+(?:an?\s+)?event|כאשר\s+(?:מגיע\s+)?אירוע)\s+"
                     rf"(?P<event>{_EVENT.pattern})(?=$|[\s,;:]|\.(?=\s|$))", body, re.I)
    if match:
        return review({"kind": "event", "event": match["event"].lower()}, match)

    match = re.match(r"^(?:when\s+(?:a\s+|the\s+)?(?:monitored\s+)?(?:service|server)\s+(?:fails|goes down)\b"
                     r"|(?:כאשר|כש)\s*(?:ה?שירות|ה?שרת)\s+(?:נכשל|נופל|נפל)(?!\w))", body, re.I)
    if match:
        return review({"kind": "event", "event": "service.failed"}, match)

    hour_suffix = rf"(?:\s+(?:at|בשעה)\s+{_CLOCK})?"
    match = re.match(rf"^(?:(?:every\s+month|monthly)\s+on\s+(?:the\s+)?|בכל\s+חודש\s+ב[-־]?\s*)"
                     rf"(?P<day>[0-9]{{1,2}})(?:st|nd|rd|th)?(?!\w){hour_suffix}", body, re.I)
    if match:
        clock = _clock(match["clock"]) or time(9)
        return review({"kind": "calendar", "timezone": zone.key, "time": clock.strftime("%H:%M"),
                       "day": int(match["day"])}, match)

    english_day = rf"(?:{_EN_DAYS})\b"
    hebrew_day = rf"(?:יום\s+)?(?:{_HE_DAYS})(?!\w)"
    match = re.match(rf"^(?:every\s+(?P<english>{english_day}(?:\s*(?:,|\band\b)\s*{english_day})*)"
                     rf"|(?:כל|בכל|מדי)\s+(?P<hebrew>{hebrew_day}(?:\s*(?:,|ו)\s*{hebrew_day})*)){hour_suffix}",
                     body, re.I)
    if match:
        clock = _clock(match["clock"]) or time(9)
        if match["english"]:
            labels = re.findall(english_day, match["english"].lower())
        else:
            labels = re.findall(rf"(?:{_HE_DAYS})(?!\w)", match["hebrew"])
        return review({"kind": "calendar", "timezone": zone.key, "time": clock.strftime("%H:%M"),
                       "weekdays": [_WEEKDAYS[label] for label in labels]}, match)

    match = re.match(rf"^(?P<frequency>every\s+(?:morning|evening|day|weekday|week)|daily|weekly"
                     rf"|(?:כל|בכל|מדי)\s+(?:בוקר|ערב|יום|שבוע)|פעם\s+בשבוע)(?!\w){hour_suffix}", body, re.I)
    if match:
        label = match["frequency"].lower().split()[-1]
        if label in {"morning", "בוקר"}:
            default = time(8)
        elif label in {"evening", "ערב"}:
            default = time(18)
        else:
            default = time(9)
        weekdays = ([0] if label in {"week", "weekly", "שבוע", "בשבוע"} else
                    list(range(5)) if label == "weekday" else list(range(7)))
        clock = _clock(match["clock"]) or default
        return review({"kind": "calendar", "timezone": zone.key, "time": clock.strftime("%H:%M"),
                       "weekdays": weekdays}, match)
    raise ValueError("Start with a supported schedule phrase or configure the exact trigger")


def event_name(value):
    """Validate a condition or webhook event using the trigger event namespace."""
    return validate_trigger({"kind": "event", "event": value})["event"]
