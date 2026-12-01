"""Answer literal field lookups in a supplied document without model inference."""

import re


_IDENTIFIER = re.compile(r"\x60([A-Za-z][A-Za-z0-9_.-]{1,63})\x60|\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b")
_LOOKUP = frozenset("""a and are as at by check cite config configuration constant constants defined defines definition
    definitions document documented field fields file for from give header in is its list literal look of or quoted
    quote read release report set setting settings show source specified string table tag the their this to up value
    values what which named keys key
    את או ב בטבלה בקובץ במקור במסמך בדוק הגדרה ההגדרות המפורש המצוטט המסמך הערך הערכים הקבוע הקבועים
    השדות והערך ומה ואת מה מהו מהם מקור ערך ערכי קרא קבוע של צטט ציין ערכים שדה שדות""".split())
_SCALAR = r'(?:"[\w .:+/-]{1,80}"|[\w][\w.:+/-]{0,79})'


def field_findings(question, sources):
    """Only an explicit single document, named fields and no additional conditions."""
    if len(sources) != 1 or not sources[0].get("complete_excerpt") or sources[0]["url"] not in question:
        return []
    source = sources[0]
    prose = question.replace(source["url"], " ")
    fields = [match[1] or match[2] for match in _IDENTIFIER.finditer(prose)]
    fields = list(dict.fromkeys(fields))
    wording = re.findall(r"[\w]+", _IDENTIFIER.sub(" ", prose).casefold())
    if not 1 <= len(fields) <= 4 or not wording or set(wording) - _LOOKUP:
        return []

    rows = []
    for key in fields:
        field = re.escape(key)
        # Each alternative matches one complete line. Preserve the key, its value
        # and the original punctuation in the displayed quote.
        line = re.compile(rf'(?m)^(?:#define[ \t]+{field}[ \t]+{_SCALAR}|'
                          rf'"?{field}"?[ \t]*[:=][ \t]*{_SCALAR},?|'
                          rf'\|?[ \t]*"?{field}"?[ \t]*\|[ \t]*{_SCALAR}[ \t]*\|?)[ \t]*$')
        matches = list(line.finditer(source["excerpt"]))
        if len(matches) != 1:
            return []
        match = matches[0]
        rows.append({"kind": "explicit", "source": source["id"], "quote": match[0],
                     "start": match.start(), "end": match.end(), "mentions": [key]})
    return rows
