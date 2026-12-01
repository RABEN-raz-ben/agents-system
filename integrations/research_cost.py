"""Compute a conditional usage charge from one dated, explicit unit rate."""

from datetime import date
from decimal import Decimal
import re


# Preserve differences between GB/GiB, hours/days, and other billing quantities.
_UNITS = {
    "hour": ("hour", "hours", "שעה", "שעות"),
    "day": ("day", "days", "יום", "ימים"),
    "seat": ("seat", "seats", "מושב", "מושבים"),
    "request": ("request", "requests", "בקשה", "בקשות"),
    "GB": ("gb",), "GiB": ("gib",), "kWh": ("kwh",),
}
_UNIT_NAME = {alias: name for name, aliases in _UNITS.items() for alias in aliases}
_UNITS_PATTERN = "|".join(sorted(_UNIT_NAME, key=len, reverse=True))
_INTEGER = r"(?:[1-9]\d{0,2}(?:,\d{3}){1,2}|[1-9]\d{0,8})"
_COUNT = re.compile(r"(?<![\w.$,\-/])(" + _INTEGER + r")\s*(" + _UNITS_PATTERN + r")(?!\w)", re.I)
_CURRENCY = r"USD|EUR|GBP|ILS|CAD|AUD|CHF|JPY"
_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_AS_OF = r"(?:as of\s+|נכון ל[־-]?\s*)"
_RATE = re.compile(
    _AS_OF + r"(?P<day>\d{4}-\d{2}-\d{2})[, :]\s*(?P<name>[\w][\w .-]{0,58}?)"
    r"(?: costs | charges | is priced at | unit rate is | עולה | בתעריף |:\s+)"
    r"(?P<currency>" + _CURRENCY + r")\s+(?P<rate>(?:0|[1-9]\d{0,7})(?:\.\d{1,8})?)"
    r"\s*(?:per\s+|/\s*|ל[־-]?)(?P<unit>" + _UNITS_PATTERN + r")\.?$", re.I,
)
# Unconsumed query terms could change the applicable rate (e.g. region or tier).
# Fail closed; the normal excerpt and model paths remain available.
_BILL_WORDS = set("""what would is be will should the how much do does cost costs price prices bill total
    for of on in with and at use using usage under a an plan charge charges per variable subtotal calculate
    please check verify include including show me compute today as from monthly
    כמה יעלה יעלו עולה עולות מה מהו מהי סך עלות העלות מחיר המחיר עבור לפי בתוכנית במסלול מסלול בחשבון
    בדוק בדקי חשב חשבי נא של את אם כולל תשלום תעריף לשלם היום""".split())
_COST_REQUEST = re.compile(r"\b(?:costs?|price|bill|subtotal|charge[s]?)\b|מחיר|עלות|יעל[וה]|עולות|עולה|תשלום", re.I)


def rate_component(question, sources, day):
    """Return a conditional subtotal, never a complete invoice or evidence of availability."""
    question = re.sub(r"https://[^\s<>]+", " ", question)
    if not _COST_REQUEST.search(question) or any(sign in question for sign in "$€₪£¥"):
        return None
    dates = set(_DATE.findall(question))
    if len(dates) > 1:
        return None
    if dates:
        try:
            day = date.fromisoformat(dates.pop())
        except ValueError:
            return None
    counts = list(_COUNT.finditer(question))
    if len(counts) != 1:
        return None
    count = counts[0]
    unit = _UNIT_NAME[count[2].casefold()]
    quantity = int(count[1].replace(",", ""))
    rest = question[:count.start()] + " " + question[count.end():]
    rest = re.sub(_AS_OF + r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2}))?",
                  " ", rest, flags=re.I)
    currencies = set(re.findall(r"\b(?:" + _CURRENCY + r")\b", rest.upper()))
    if len(currencies) > 1:
        return None
    findings = {}
    for source in sources:
        for line in re.finditer(r"[^\n]+", source["excerpt"]):
            quote = line[0].strip()
            rate = _RATE.fullmatch(quote)
            if not rate or rate["day"] != day.isoformat() or _UNIT_NAME[rate["unit"].casefold()] != unit:
                continue
            name, currency = rate["name"], rate["currency"].upper()
            entity = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.I)
            if not entity.search(rest) or (currencies and currency not in currencies):
                continue
            remaining = entity.sub(" ", rest)
            words = set(re.findall(r"[\w]+", remaining.casefold()))
            if words - _BILL_WORDS - {currency.casefold()}:
                continue
            value = Decimal(rate["rate"])
            amount = value * quantity
            formula = f"{quantity} × {currency} {value:f} = {currency} {amount:f}"
            label = ("רכיב שימוש בהנחה שכל היחידות מחויבות בתעריף המצוטט"
                     if re.search("[א-ת]", question) else "Usage component if all units are billed at the quoted rate")
            start = line.start() + len(line[0]) - len(line[0].lstrip())
            findings[(name.casefold(), value, currency)] = {
                "kind": "calculated", "source": source["id"], "start": start, "end": start + len(quote),
                "quote": quote, "text": f"{label} · {formula}", "subject": name,
                "quantity": quantity, "unit": unit, "rate": str(value), "amount": str(amount), "currency": currency,
            }
    return next(iter(findings.values())) if len(findings) == 1 else None
