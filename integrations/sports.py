"""Read one selected club's public ESPN schedule for a last-match score question."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import re

from .adapter_support import json_response
from .net import MAX_RESPONSE_BYTES, NetworkDenied, NetworkUnavailable, PublicHTTP
from .sdk import IntegrationError

HOST = "site.api.espn.com"
# ESPN men's soccer club identifiers. Restrict requests to a known, exact club alias.
_CLUBS = {
    "83": ("Barcelona", "ברצלונה", "FC Barcelona", "Barça", "בארסה"),
    "86": ("Real Madrid", "ריאל מדריד"),
    "359": ("Arsenal", "ארסנל"),
    "364": ("Liverpool", "ליברפול"),
    "382": ("Manchester City", "מנצ'סטר סיטי"),
    "360": ("Manchester United", "מנצ'סטר יונייטד"),
}
_ALIASES = {alias.casefold(): key for key, names in _CLUBS.items() for alias in names}
_CLUB = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(_ALIASES, key=len, reverse=True))) + r")(?!\w)")
_LAST = r"(?:last|latest|most recent|previous) (?:completed |finished )?(?:game|match)"
_EN = re.compile(
    rf"(?:what (?:was|is) the (?:score|result) (?:of|in|for) CLUB(?:'s)? {_LAST}"
    rf"|how many goals did CLUB (?:concede|allow|score) in (?:its|their|the) {_LAST}"
    rf"|(?:what (?:was|is) )?CLUB(?:'s)? {_LAST} (?:score|result))"
)
_HE_GOALS = r"(?:קיבלה|ספגה|הבקיעה|כבשה)"
_HE = re.compile(
    rf"(?:כמה (?:גולים|שערים) (?:CLUB {_HE_GOALS}|{_HE_GOALS} CLUB) במשחק האחרון"
    r"|מה (?:הייתה |היתה |היה )?(?:התוצאה במשחק האחרון של CLUB|תוצאת המשחק האחרון של CLUB"
    r"|התוצאה של CLUB במשחק האחרון)"
    r"|(?:איך|כמה) (?:הסתיים|נגמר) המשחק האחרון של CLUB)"
)


@dataclass(frozen=True)
class Selection:
    club: str
    language: str

    @property
    def url(self):
        return f"https://{HOST}/apis/site/v2/sports/soccer/all/teams/{self.club}/schedule"


def selection(question):
    text = " ".join(question.strip().casefold().replace("’", "'").replace("׳", "'").split()).rstrip("?.! ")
    clubs = list(_CLUB.finditer(text))
    if len(clubs) == 1:
        club = clubs[0]
        template = text[:club.start()] + "CLUB" + text[club.end():]
        for language, pattern in (("he", _HE), ("en", _EN)):
            if pattern.fullmatch(template):
                return Selection(_ALIASES[club.group()], language)
    return None


def _date(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError
    return stamp.astimezone(timezone.utc)


def _goals(team, field):
    score = team["score"][field]
    if type(score) not in {int, float} or not 0 <= score <= 100 or int(score) != score:
        raise ValueError
    return int(score)


def _goals_hebrew(verb, count):
    if count == 0:
        return f"לא {verb} שערים"
    amount = {1: "שער אחד", 2: "שני שערים"}.get(count, f"{count} שערים")
    return f"{verb} {amount}"


def _opponent(team, language):
    identifier = team["team"]["id"]
    if identifier in _CLUBS:
        return _CLUBS[identifier][int(language == "he")]
    name = team["team"]["displayName"]
    if not re.fullmatch(r"[\w .&'’()-]{1,80}", name):
        raise ValueError
    return name


def _summary(data, selected, now):
    if (data["team"]["id"] != selected.club or not isinstance(data["events"], list)
            or not 1 <= len(data["events"]) <= 160
            or not now - timedelta(days=2) <= _date(data["timestamp"]) <= now + timedelta(minutes=5)):
        raise ValueError
    completed = []
    for event in data["events"]:
        for game in event["competitions"]:
            state = game["status"]["type"]
            if state["completed"] is True and state["state"] == "post":
                when = _date(game["date"])
                if when <= now:
                    completed.append((when, game))
    when, game = max(completed, key=lambda entry: entry[0])
    state = game["status"]["type"]["name"]
    if state not in {"STATUS_FULL_TIME", "STATUS_FINAL", "STATUS_FINAL_AET", "STATUS_FINAL_PEN"}:
        raise ValueError
    first, second = game["competitors"]
    if first["team"]["id"] != selected.club:
        first, second = second, first
    if first["team"]["id"] != selected.club or second["team"]["id"] == selected.club:
        raise ValueError
    scored, conceded = _goals(first, "value"), _goals(second, "value")
    he = selected.language == "he"
    club = _CLUBS[selected.club][he]
    opponent = _opponent(second, selected.language)
    date = when.strftime("%d.%m.%Y" if he else "%Y-%m-%d")
    text = (f"במשחק האחרון מול {opponent} ב־{date} (UTC), {club} "
            f"{_goals_hebrew('כבשה', scored)} ו{_goals_hebrew('ספגה', conceded)}." if he else
            f"In their last match on {date} (UTC), {club} scored {scored} and conceded {conceded} against {opponent}.")
    if state == "STATUS_FINAL_AET":
        text += " התוצאה כוללת הארכה." if he else " The score includes extra time."
    if state == "STATUS_FINAL_PEN":
        home_pens, away_pens = _goals(first, "shootoutScore"), _goals(second, "shootoutScore")
        text += (f" בדו־קרב הפנדלים {club} כבשה {home_pens} ויריבתה {away_pens}." if he else
                 f" In the separate penalty shootout, {club} converted {home_pens} and {opponent} converted {away_pens}.")
    return text


async def read(selected, capability, transport, activity):
    if activity:
        activity("fetch", HOST)
    # This raw schedule is larger than the SDK's 192 KB result limit. Only its
    # verified match summary enters the SDK report, under the usual result limits.
    client = transport if transport is not None else PublicHTTP()
    try:
        response = await client.request("GET", selected.url, allowed_hosts=(HOST,),
                                        headers={"Accept": "application/json"},
                                        max_bytes=MAX_RESPONSE_BYTES, timeout=capability.timeout)
    except NetworkDenied:
        raise IntegrationError("destination_denied", "The request was outside public egress policy") from None
    except NetworkUnavailable:
        raise IntegrationError("sports_unavailable", "ESPN could not return the selected club’s schedule.") from None
    if 300 <= response.status < 400:
        raise IntegrationError("redirect_denied", "ESPN returned a redirect")
    now = datetime.now(timezone.utc)
    try:
        if (response.status != 200 or len(response.body) > MAX_RESPONSE_BYTES
                or response.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json"):
            raise ValueError
        text = _summary(json_response(response), selected, now)
    except (ValueError, TypeError, KeyError, AttributeError, IntegrationError):
        raise IntegrationError("sports_unavailable", "ESPN could not verify the last completed match.") from None
    return {"url": selected.url, "title": f"ESPN · {_CLUBS[selected.club][0]}", "text": text,
            "sha256": hashlib.sha256(response.body).hexdigest(), "retrieved_at": now.isoformat(), "truncated": False}
