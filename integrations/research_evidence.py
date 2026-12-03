"""Evidence attached to a single approved read. No network, tools, model or state."""

from datetime import date, datetime, timezone
import re
from urllib.parse import urlsplit

from . import sports
from .research_cost import rate_component
from .research_fields import field_findings
from .research_relevance import live_passage, live_topic, requested_day
from .research_traversal import terms


# The first expression identifies a requested check. The second finds a possible
# supporting passage. A mention is useful for planning, but never proves entitlement.
_MONEY = r"(?:[$€£₪]\s*\d|\b(?:USD|GBP|EUR|ILS|NIS)\s*\d|\d[\d.,]*\s*(?:[$€£₪]|USD|GBP|EUR|ILS|NIS|שקל))"
_FACETS = {
    "price": (r"\b(?:pric\w*|costs?|fees?|charges?)\b|מחיר|עלות|תעריף", _MONEY, "price and currency", "מחיר ומטבע"),
    "stock": (r"\bstock\b|inventory|מלאי", r"in stock|out of stock|stock (?:level|status)|sold out|במלאי|המלאי אזל", "stock", "מלאי"),
    "ordering": (r"\border(?:able)?\b|\bbook(?:able)?\b|להזמין|הזמנה", r"(?:can|cannot|can't|available to|unable to) (?:order|book)|book now|available for (?:order|booking)|pre.?order|הזמנה מוקדמת|ניתן להזמין|אפשר להזמין|לא זמין להזמנה", "ability to order", "אפשרות להזמין"),
    "eligibility": (r"\beligib\w*|qualif(?:y|ies)|זכא|להירשם", r"eligib|qualif|may (?:apply|join)|open to|זכא|רשאי|פתוח ל", "eligibility", "זכאות"),
    "deadline": (r"deadline|closing date|מועד אחרון|עד מתי", r"deadline|close[sd]? (?:on|at)|submit by|מועד אחרון|הגשה עד", "deadline", "מועד אחרון"),
    "refund": (r"refund|cancell?ation|החזר|ביטול", r"refund|cancell?ation|החזר|ביטול", "refund or cancellation terms", "החזר או ביטול"),
    "release": (r"stable (?:release|version)|latest (?:release|version)|גרסה יציבה|הגרסה היציבה", r"\bv?\d+\.\d+\b", "release version", "מספר גרסה"),
    "effective": (r"effective date|enter(?:s|ed)? into (?:force|effect)|כניסה לתוקף|נכנס.{0,3} לתוקף", r"effective (?:from|on|date)|in(?:to)? force|תחול(?:ה|תו)|לתוקף", "effective date", "מועד תחולה"),
}
_FACETS = {key: (re.compile(ask, re.I), re.compile(support, re.I), en, he)
           for key, (ask, support, en, he) in _FACETS.items()}
_TRANSIENT = re.compile(r"\b(?:available|availability|inventory|stock|today|right now|prices?|pricing|costs?|fees?|charges?|bookable)\b|היום|כרגע|מלאי|מחיר|עלות|תעריף|זמינות|להזמין", re.I)
_LATEST = re.compile(r"\b(?:latest|currently|current|now)\b|עדכני|כיום|הנוכח", re.I)
_DOCUMENT = re.compile(r"\b(?:manual|documentation|architecture|specification|historical|annual report)\b|תיעוד|מפרט|היסטורי|דוח שנתי", re.I)
# Only language assigning a date to a *status* supplies an observation date.
# Page update, publication, effective and retrieval times have different meanings.
_OBSERVATION = re.compile(r"(?:as (?:of|at)|status (?:on|at)|observed(?: on| at)?|checked(?: on| at)?|נכון ל(?:מועד|יום|תאריך)?[־-]?|נבדק ב[־-]?)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2})(?!\d)", re.I)
_TIMESTAMP = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?(?!\d)", re.I)
_NOW = re.compile(r"\b(?:today|currently|current|now|latest)\b|היום|כעת|כיום|כרגע", re.I)
_HISTORICAL = re.compile(r"\b(?:historical|historically|was|were|in 20\d\d)\b|היסטור|היה ב", re.I)
_COMPARE = re.compile(r"\b(?:compare|versus|vs|contrast)\b|השוו|השווה|לעומת", re.I)
_SCOPE = re.compile(r'"([^"\n]{2,60})"|“([^”\n]{2,60})”|(?<!\w)([\w.-]*[a-zA-Z][\w.-]*\d[\w.-]*|\d+(?:\.\d+){1,4}|\d+\s*(?:GiB|GB|MiB|TB|GB/s|GPU)s?)(?!\w)', re.I)
_SENTENCE = re.compile(r"[^\n]+?(?:[.!?](?=\s|$)|(?=\n|$))")
_STATUS_VALUE = re.compile(
    r"\b(?:not (?:currently )?out of stock|לא אזל מהמלאי|"
    r"(?P<negative>(?:not (?:currently |yet )?|no longer |never )in stock|out of stock|sold out|"
    r"אזל מהמלאי|(?:לא|אינו|אינה) (?:קיים |קיימת |זמין |זמינה )?במלאי)|"
    r"(?:(?:currently )?in stock|(?:קיים |קיימת |זמין |זמינה )?במלאי))\b", re.I)
_ELIGIBILITY_VALUE = re.compile(
    r"\b(?:not ineligible|(?P<negative>(?:not (?:currently |yet )?|no longer |never )eligible|ineligible|"
    r"(?:לא|אינו|אינה|אינם) זכאי(?:ת|ם|ות)?)|eligible|זכאי(?:ת|ם|ות)?)\b", re.I)
_CONDITIONAL = re.compile(r"\b(?:only if|unless|subject to|provided that|רק אם|בתנאי|בכפוף)\b", re.I)
_UNCONFIRMED = re.compile(
    r"\b(?:(?:unclear|unknown|unconfirmed|cannot confirm|could not confirm) (?:if|whether)|"
    r"לא (?:ברור|ידוע) אם|לא (?:אושר|אומת) ש[א-ת]*)\b", re.I)
_AMOUNT = re.compile(_MONEY + r"(?:[\d.,]*)", re.I)
_POS_ORDER = re.compile(r"\b(?:can (?:order|book)|orderable|bookable|available (?:to|for) (?:order|book))\b|(?<!לא )(?<!אי )(?:ניתן|אפשר) להזמין", re.I)
_NEG_ORDER = re.compile(r"pre[- ]?order|not (?:yet )?available|cannot (?:order|book)|out of stock|הזמנה מוקדמת|לא ניתן להזמין|אזל מהמלאי", re.I)


def cache_age(question):
    if _TRANSIENT.search(question) or _LATEST.search(question):
        return 0
    return 900 if _DOCUMENT.search(question) else 0


_PREFERENCE = re.compile(r"(?:\b(?:preferably|ideally|prefer)\b|רצוי|עדיף).*?(?=\b(?:must|required)\b|חובה|[;?!]|$)", re.I)


def _question_checks(question):
    clean = _TIMESTAMP.sub(" ", re.sub(r"https?://\S+", "", question))
    required = _PREFERENCE.sub(" ", clean)
    checks = [(k, bool(ask.search(required))) for k, (ask, _, _, _) in _FACETS.items() if ask.search(clean)]
    literals = [next(part for part in match.groups() if part).strip(".,-") for match in _SCOPE.finditer(clean)]
    return checks, [(value, _includes(required, value)) for value in dict.fromkeys(literals)][:12]


def _mentioned(key, passage):
    return bool(_FACETS[key][1].search(passage))


def _includes(passage, literal):
    return bool(re.search(r"(?<!\w)" + re.escape(literal) + r"(?!\w)", passage, re.I))


def _status_date(passage):
    days = set()
    for value in _OBSERVATION.findall(passage):
        try:
            days.add(date.fromisoformat(value))
        except ValueError:
            continue
    # Multiple different 'as of' statements in one passage need interpretation.
    return next(iter(days)) if len(days) == 1 else None


def _reference_day(question, today):
    # In "today compared with the price as of <old date>", the latter constrains
    # the historical half. An explicit introductory reference date sets the run day.
    if _NOW.search(question) and not _OBSERVATION.match(question.lstrip()):
        return today
    return _status_date(question) or today


def source_conflicts(sources):
    # Compare only matching sentence frames, context and units. Different tiers,
    # quantities or locations must not be collapsed just because a number differs.
    comparisons = {}
    conflicts = []
    for row in sources:
        for match in _SENTENCE.finditer(row["excerpt"]):
            sentence = " ".join(match[0].casefold().split())
            for field, pattern in (("stock", _STATUS_VALUE), ("eligibility", _ELIGIBILITY_VALUE), ("price", _AMOUNT)):
                values = list(pattern.finditer(sentence))
                if len(values) != 1:
                    continue
                value = values[0]
                if field == "price":
                    normalized = value[0]
                    replacement = re.sub(r"[\d.,]+", "#", normalized)
                else:
                    normalized = "negative" if value["negative"] else "positive"
                    replacement = "#" + field
                frame = sentence[:value.start()] + replacement + sentence[value.end():]
                # 'Price: $...' alone lacks a subject. Include title for short rows.
                if len(terms(frame)) < 3:
                    frame = row.get("title", "").casefold() + " " + frame
                key = field, frame
                earlier = comparisons.setdefault(key, (normalized, row["id"]))
                if earlier[0] != normalized and earlier[1] != row["id"]:
                    pair = {"field": field, "sources": [earlier[1], row["id"]]}
                    if pair not in conflicts and len(conflicts) < 8:
                        conflicts.append(pair)
    return conflicts


def _gap(code, **detail):
    return {"reason": code, **detail}


def _review(question, sources, today):
    fields, literals = _question_checks(question)
    checks = []
    for field, required in fields:
        checks.append({"field": field, "required": required, "mentions": [r["id"] for r in sources if _mentioned(field, r["excerpt"])]})
    for literal, required in literals:
        checks.append({"literal": literal, "required": required, "mentions": [r["id"] for r in sources if _includes(r["excerpt"], literal)]})
    gaps = [_gap("unlocated", **{k: v for k, v in check.items() if k not in {"mentions", "required"}})
            for check in checks if check["required"] and not check["mentions"]]
    observation_days = {row["id"]: _status_date(row["excerpt"]) for row in sources}
    volatile = bool(_TRANSIENT.search(question) and (_NOW.search(question) or not _HISTORICAL.search(question)))
    target_day = _reference_day(question, today)
    if live_topic(question):
        target_day = requested_day(question, today) or target_day
        observation_days = {r["id"]: target_day if live_passage(question, r, today) else None for r in sources}
        volatile = True
    if volatile:
        dated = [k for k, value in observation_days.items() if value == target_day]
        if not dated:
            gaps.append(_gap("current_observation_missing", date=target_day.isoformat()))
    return checks, gaps, volatile, observation_days


def needs_search(question, sources):
    if not sources:
        return True
    ranked = [dict(row, id=row.get("id", f"S{i}")) for i, row in enumerate(sources, 1)]
    _, gaps, _, _ = _review(question, ranked, datetime.now(timezone.utc).date())
    return bool(gaps or source_conflicts(ranked) or not any(row.get("relevance", 0) for row in ranked))


def nearby_context(passage, quote):
    start = passage.index(quote)
    # Pass the surrounding source text to the verifier, including omitted qualifiers.
    return passage[max(0, start - 180):start + len(quote) + 180]


def claim_context_supported(text, quote, passage):
    context = nearby_context(passage, quote)
    if _POS_ORDER.search(text) and (not _POS_ORDER.search(quote) or _NEG_ORDER.search(context)):
        return False
    start = passage.index(quote)
    sentences = " ".join(m[0] for m in _SENTENCE.finditer(passage)
                         if m.end() > start and m.start() < start + len(quote))
    for pattern in (_STATUS_VALUE, _ELIGIBILITY_VALUE):
        claim_states = {bool(m["negative"]) for m in pattern.finditer(text)}
        if not claim_states:
            continue
        # Requiring agreement in the complete sentence catches quotes cropped
        # immediately after "not yet" or before a condition.
        quoted_states = {bool(m["negative"]) for m in pattern.finditer(quote)}
        context_states = {bool(m["negative"]) for m in pattern.finditer(sentences)}
        if (claim_states != quoted_states or claim_states != context_states
                or _CONDITIONAL.search(sentences) and not _CONDITIONAL.search(text)
                or _UNCONFIRMED.search(sentences) and not _UNCONFIRMED.search(text)):
            return False
    def amounts(statement):
        return {s.group().rstrip(".,").casefold() for s in _AMOUNT.finditer(statement)}
    return amounts(text).issubset(amounts(quote))


def _anchor(source, quote):
    start = source["excerpt"].index(quote)
    return {"source": source["id"], "start": start, "end": start + len(quote), "quote": quote}


# Narrow extractive answer: one quoted product, one simple question and one
# explicitly dated statement declaring its own value. Preserve all qualifiers.
_NAMED_PRICE = re.compile(r'(?:what is (?:the )?price of|מה המחיר של) ["“]([^"”\n]{2,60})["”](?: (?:today|היום))?\s*[?？]?', re.I)
_PRICE_RELATION = re.compile(r"(?: costs? | is priced at | price (?:is |of )?| עולה | במחיר )", re.I)


def _dated_price(question, sources, day):
    requested = _NAMED_PRICE.fullmatch(question.strip())
    if not requested:
        return []
    entity = requested[1]
    candidates = []
    values = set()
    for source in sources:
        for match in _SENTENCE.finditer(source["excerpt"]):
            statement = match[0].strip()
            stamp = _OBSERVATION.match(statement)
            if not stamp or not _includes(statement, entity) or _status_date(statement) != day:
                continue
            amounts = list(_AMOUNT.finditer(statement))
            if len(amounts) != 1:
                return []
            # Only select a direct price of this subject. Other phrasing remains an excerpt.
            subject = statement.casefold().index(entity.casefold())
            before = statement[stamp.end():subject].strip(" ,:–-")
            relation = statement[subject + len(entity):amounts[0].start()]
            after = statement[amounts[0].end():].strip(" .")
            if before or after or not _PRICE_RELATION.fullmatch(relation):
                continue
            values.add(amounts[0][0].rstrip(".,").casefold())
            candidates.append({**_anchor(source, statement), "kind": "explicit", "mentions": ["price", entity]})
    return candidates[:1] if len(values) == 1 else []


def _interpretation(question, row, source, checks, conflicts, volatile, today):
    quote, claim = row.get("quote"), row.get("text")
    passage = source["excerpt"]
    if not quote or not claim or quote not in passage or not claim_context_supported(claim, quote, passage):
        return None
    start = passage.index(quote)
    context = " ".join(m[0] for m in _SENTENCE.finditer(passage)
                       if m.end() > start and m.start() < start + len(quote))
    mentions = []
    for check in checks:
        if "field" in check:
            field = check["field"]
            if _mentioned(field, context):
                mentions.append(field)
            elif _FACETS[field][0].search(claim) or _mentioned(field, claim):
                return None
        else:
            value = check["literal"]
            if _includes(context, value):
                mentions.append(value)
            elif check["required"] and (not _COMPARE.search(question) or _includes(claim, value)):
                return None
    if any(c["field"] in mentions and source["id"] in c["sources"] for c in conflicts):
        return None
    if live_topic(question):
        if not live_passage(question, dict(source, excerpt=context), today):
            return None
    elif volatile and (_TRANSIENT.search(claim) or set(mentions) & {"price", "stock", "ordering"}):
        anchored_day = _status_date(context)
        target = _reference_day(question, today)
        historical_part = (anchored_day is not None and _status_date(claim) == anchored_day
                           and anchored_day.isoformat() in question and not _NOW.search(claim))
        if anchored_day != target and not historical_part:
            return None
    return {**_anchor(source, quote), "kind": "interpretation", "text": claim, "mentions": mentions}


def _publisher(url):
    parts = urlsplit(url)
    if parts.hostname == "web.archive.org":
        # A dated snapshot republishes its origin; a calendar or archive search has no publisher identity.
        snapshot = re.fullmatch(r"/web/\d{14}(?:id_)?/(https?://[^/]+(?:/.*)?)", parts.path)
        if not snapshot:
            return None
        try:
            parts = urlsplit(snapshot[1])
        except ValueError:
            return None
        if not parts.hostname or parts.hostname == "web.archive.org" or parts.username or parts.password:
            return None
    labels = (parts.hostname or "").rstrip(".").lower().split(".")
    # Country-code domains often group publishers under a category like co.uk.
    category = len(labels) >= 3 and labels[-2] in {"ac", "co", "com", "edu", "gov", "net", "org"}
    count = 3 if len(labels[-1]) == 2 and category else 2
    return ".".join(labels[-count:])


def _independent(origin, peer, primary_quote):
    if not peer:
        return False
    publisher, other_publisher = _publisher(origin["url"]), _publisher(peer["url"])
    if not publisher or not other_publisher or publisher == other_publisher:
        return False
    original = " ".join(origin["excerpt"].casefold().split())
    other = " ".join(peer["excerpt"].casefold().split())
    quote = " ".join(primary_quote.casefold().split())
    return not (original in other or other in original or len(quote.split()) >= 6 and quote in other
                or origin.get("sha256") and origin["sha256"] == peer.get("sha256"))


_NEGATION = re.compile(r"\b(?:not|no|never|without|false|לא|אין|אינו|אינה|ללא)\b|n[’']t\b", re.I)


def edition_years(question, title):
    """Numbers requested as answers must occur in the quote; only allow an event's given edition."""
    if re.search(r"\b(?:when|what (?:date|year)|which (?:date|year)|מתי|באיזו שנה|באיזה תאריך)\b", question, re.I):
        return set()
    years = set(re.findall(r"\b(?:1\d{3}|20\d{2})\b", question)) & set(re.findall(r"\b(?:1\d{3}|20\d{2})\b", title))
    overlap = terms(question) & terms(title) - years - {"web", "year", "date", "was", "were", "this"}
    return years if len(overlap) >= 2 else set()


def peer_anchor(origin, peer, claim, primary_quote, peer_quote, *, question=""):
    """Bind a verifier-selected passage to a separate publication and stored excerpt."""
    if not _independent(origin, peer, primary_quote) or not isinstance(peer_quote, str) or not 8 <= len(peer_quote) <= 450:
        return None
    passage = peer["excerpt"]
    matches = list(re.finditer(r"\s+".join(map(re.escape, peer_quote.split())), passage)) if peer_quote.strip() else []
    if len(matches) != 1:
        return None
    match = matches[0]
    quote = match[0]
    sentence_context = " ".join(item[0] for item in _SENTENCE.finditer(passage)
                                if item.end() > match.start() and item.start() < match.end())
    normalized = " ".join(quote.casefold().split())
    # For an English answer naming previously unknown parties, a passage about only one of
    # them cannot establish their relationship. A surrounding headline can identify the subject
    # but a coincidental lead/score does not establish the other participant.
    new_names = set(re.findall(r"\b[A-Z][a-z]{2,}\b", claim)) - {
        "The", "This", "That", "They", "According", "During", "After", "Before", "January", "February", "March",
        "April", "May", "June", "July", "August", "September", "October", "November", "December",
    }
    if any(name.casefold() not in question.casefold() and _includes(primary_quote, name)
           and not _includes(quote, name) for name in new_names):
        return None
    outcome = re.match(r"(?:The )?([A-Z][a-z]+) (?:won|defeated|beat|secured)\b", claim)
    if outcome and re.search(r"\b(?:won|winner|beat|defeated)\b", question, re.I):
        # Being mentioned at a final, leading it or winning an earlier round doesn't
        # establish the winner. Check the identified party actually owns a victory predicate.
        winner = re.escape(outcome[1])
        active = rf"\b{winner}(?:['’]s)? (?:team |finally |ultimately |also |then |went on to |had |has )*(?:won|wins?|victory|beat|defeated|secured|triumphed)\b"
        passive = rf"\b(?:defeated|beaten|won) by (?:the )?{winner}\b|\blost to {winner}\b"
        if not re.search(active + "|" + passive, quote, re.I):
            return None
    scope_years = edition_years(question, peer.get("title", ""))
    if (len(quote) > 450 or len(normalized.split()) >= 6 and normalized in " ".join(origin["excerpt"].casefold().split())
            or bool(_NEGATION.search(claim)) != bool(_NEGATION.search(sentence_context))
            or not set(re.findall(r"\d+", claim)) <= set(re.findall(r"\d+", quote)) | scope_years
            or not claim_context_supported(claim, quote, passage)):
        return None
    return _anchor(peer, quote)


def peer_candidates(question, claim, sources):
    """Shortlist exact peer sentences, never primary excerpts, for an entailment decision."""
    origin = next(row for row in sources if row["id"] == claim["source"])
    query_terms = terms(question)
    claim_terms = terms(claim["text"])
    choices = []
    for peer in sources:
        if not _independent(origin, peer, claim["quote"]):
            continue
        ranked = []
        excerpt = peer["excerpt"]
        sentences = list(_SENTENCE.finditer(excerpt))
        for i, sentence in enumerate(sentences):
            best_score = -1
            for following in sentences[i:i + 6]:
                quote = excerpt[sentence.start():following.end()].strip()
                if len(quote) > 450:
                    break
                tokens = terms(quote)
                score = len(tokens & (claim_terms - query_terms)) * 4 + len(tokens & claim_terms) + len(tokens & query_terms)
                if score <= best_score:
                    continue
                anchor = peer_anchor(origin, peer, claim["text"], claim["quote"], quote, question=question)
                if anchor:
                    best_score = score
                    ranked.append((score, anchor))
        # Retain alternative readings from multiple publishers rather than spending the entire
        # prompt on near-identical windows from one long article.
        ranked.sort(key=lambda pair: (-pair[0], len(pair[1]["quote"])))
        retained = []
        for pair in ranked:
            anchor = pair[1]
            if any(min(anchor["end"], other["end"]) - max(anchor["start"], other["start"])
                   >= min(len(anchor["quote"]), len(other["quote"])) / 2 for _, other in retained):
                continue
            retained.append(pair)
            if len(retained) == 2:
                break
        choices.extend(retained)
    return [anchor for _, anchor in sorted(choices, key=lambda pair: -pair[0])[:8]]


def _price_peer(question, finding, origin, sources, day):
    # The extractive price path has no model. Match the named product, price,
    # currency and observation day in the same unqualified pricing statement.
    request = _NAMED_PRICE.fullmatch(question.strip())
    amounts = _AMOUNT.findall(finding["quote"])
    if not request or len(amounts) != 1:
        return None
    subject = re.escape(request[1])
    value = re.escape(amounts[0].rstrip(".,"))
    direct = re.compile(r"(?<!\w)" + subject + _PRICE_RELATION.pattern + value + r"(?![\d.,]\d|\w)", re.I)
    for peer in sources:
        for match in _SENTENCE.finditer(peer["excerpt"]):
            quote = match[0].strip()
            if (_status_date(quote) == day and len(_AMOUNT.findall(quote)) == 1 and direct.search(quote)
                    and not _CONDITIONAL.search(quote) and not _UNCONFIRMED.search(quote)):
                anchor = peer_anchor(origin, peer, finding["quote"], finding["quote"], quote)
                if anchor:
                    return anchor
    return None


def assess(question, sources, claims, *, as_of=None, score_summary=None, require_corroboration=False):
    """Build a bounded ledger. Offsets index the stored scrubbed excerpt, not raw bytes."""
    today = as_of if as_of is not None else datetime.now(timezone.utc).date()
    checks, gaps, volatile, observed = _review(question, sources, today)
    conflicts = source_conflicts(sources)
    by_id = {row["id"]: row for row in sources}
    findings = []
    for row in claims:
        src = by_id.get(row.get("source"))
        if src:
            finding = _interpretation(question, row, src, checks, conflicts, volatile, today)
            if finding:
                if row.get("corroboration"):
                    peer = row["corroboration"]
                    anchor = peer_anchor(src, by_id.get(peer["source"]), finding["text"], finding["quote"], peer["quote"], question=question)
                    if anchor:
                        finding["corroboration"] = anchor
                findings.append(finding)
    if claims and (len(findings) < len(claims) or any(row.get("partial") for row in claims)):
        gaps.append(_gap("incomplete_support"))
    if findings:
        mentioned = {label for finding in findings for label in finding["mentions"]}
        for check in checks:
            label = check.get("field", check.get("literal"))
            if check["required"] and check["mentions"] and label not in mentioned:
                gaps.append(_gap("unconfirmed", **{k: v for k, v in check.items() if k in {"field", "literal"}}))
    if not findings and live_topic(question) and not conflicts:
        for source in sources:
            quote = live_passage(question, source, today)
            if quote:
                findings.append({**_anchor(source, quote), "kind": "explicit", "mentions": []})
        if findings:
            # A dated dispatch verifies the reported event. An open-ended roundup
            # may have other developments and a forecast may cover other measures.
            gaps.append(_gap("coverage_incomplete"))
    if not findings and not (gaps or conflicts):
        findings = _dated_price(question, sources, today) or field_findings(question, sources)
    chosen_club = sports.selection(question) if score_summary else None
    if (chosen_club and len(sources) == 1 and sources[0]["url"] == chosen_club.url
            and score_summary == sources[0]["excerpt"]):
        findings = [{**_anchor(sources[0], score_summary), "kind": "explicit", "mentions": []}]
        gaps = []
    # Detect identical passages across publishers even if page chrome / body hashes differ.
    duplicates, seen_terms, seen_hash = [], {}, {}
    for src in sources:
        canonical = " ".join(src["excerpt"].casefold().split())
        body_hash = src.get("sha256")
        original = seen_terms.get(canonical) or (seen_hash.get(body_hash) if body_hash else None)
        if original:
            duplicates.append({"source": src["id"], "same_as": original})
        else:
            seen_terms[canonical] = src["id"]
            if body_hash:
                seen_hash[body_hash] = src["id"]
    if require_corroboration:
        for finding in findings:
            if finding["kind"] == "explicit":
                peer = _price_peer(question, finding, by_id[finding["source"]], sources, _reference_day(question, today))
                if peer:
                    finding["corroboration"] = peer
        if not findings or not all("corroboration" in finding for finding in findings):
            gaps.append(_gap("independent_source_missing"))
    complete = bool(findings and not gaps and not conflicts)
    if not findings:
        if not gaps and not conflicts:
            gaps.append(_gap("no_supported_answer"))
        for source in sources:
            if live_topic(question):
                continue
            if any(x["source"] == source["id"] for x in duplicates):
                continue
            passage = source["excerpt"]
            candidates = list(_SENTENCE.finditer(passage))
            if not candidates:
                continue
            def rank(match):
                return sum(_mentioned(k["field"], match[0]) if "field" in k else _includes(match[0], k["literal"])
                           for k in checks), len(terms(question) & terms(match[0]))
            best = max(candidates, key=rank)
            # Preserve tabular headers and local conditions. Keep the document's word order.
            start = max(0, min(best.start() - 150, len(passage) - 420))
            quote = passage[start:start + 420].strip()
            findings.append({**_anchor(source, quote), "kind": "excerpt"})
    if not complete and not conflicts:
        component = rate_component(question, sources, _reference_day(question, today))
        if component:
            findings.append(component)
    return {"as_of_utc": today.isoformat(), "status": "supported" if complete else "partial",
            "constraints": checks, "findings": findings, "gaps": gaps, "conflicts": conflicts,
            "duplicates": duplicates, "observation_dates": {k: v.isoformat() for k, v in observed.items() if v}}


def render_answer(question, sources, ledger, *, score_summary=None):
    he = bool(re.search(r"[א-ת]", question))

    def literal(value):
        return re.sub(r"([\\`*_{}\[\]()<>#!|~:])", r"\\\1", " ".join(value.split()))

    if not sources:
        return ("לא הצלחתי לאמת תשובה לשאלה במקורות הזמינים." if he else
                "I could not verify an answer to the question from the available sources.")
    if ledger["status"] == "supported":
        lines = []
        for row in ledger["findings"]:
            refs = f"[{row['source']}]"
            if peer := row.get("corroboration"):
                refs += f" [{peer['source']}]"
            lines.append(f"{literal(row.get('text', row['quote']))} {refs}")
    elif all(source.get("product_overview") for source in sources):
        lines = ["הכלים שמצאתי בתיעוד הרשמי שלהם" if he else "Tools found in their official documentation"]
        lines.extend(f"{literal(s['title'])} [{s['id']}]" for s in sources)
    else:
        lines = []
        if not any(f["kind"] in {"interpretation", "explicit"} for f in ledger["findings"]):
            lines.extend(["לא הצלחתי לאמת תשובה מלאה מתוך המקורות." if he else
                          "I could not verify a complete answer from these sources.",
                          "קטעים מהמקורות" if he else "Source excerpts"])
        for row in ledger["findings"]:
            if row["kind"] == "calculated":
                label = "חישוב" if he else "Calculation"
                lines.append(f"{label} — {literal(row['text'])} [{row['source']}]")
            elif row["kind"] in {"interpretation", "explicit"}:
                lines.append(f"{literal(row.get('text', row['quote']))} [{row['source']}]")
            else:
                lines.append(f"> {literal(row['quote'])} [{row['source']}]")
    missing = []
    for gap in ledger["gaps"]:
        if gap["reason"] in {"unlocated", "unconfirmed"}:
            missing.append(_FACETS[gap["field"]][3 if he else 2] if "field" in gap else gap["literal"])
        elif gap["reason"] in {"coverage_incomplete", "incomplete_support"}:
            missing.append("כיסוי מלא של הבקשה" if he else "full coverage of the requested information")
        elif gap["reason"] == "independent_source_missing":
            missing.append("אימות הממצא בפרסום עצמאי נוסף" if he else "corroboration of the finding by an independent publisher")
        elif gap["reason"] == "conflict_outside_citation_limit":
            lines.append("מקור נוסף שנקרא חלק על הנתון." if he else "Another source read in this run disagreed.")
        elif gap["reason"] == "current_observation_missing":
            missing.append(("אימות תוקף הנתון ליום " if he else "an observation applicable on ") + gap["date"])
    if missing:
        lines.append(("טרם אומתו — " if he else "Still unverified — ") + literal(", ".join(missing)) + ".")
    for conflict in ledger["conflicts"]:
        refs = " ".join(f"[{s}]" for s in conflict["sources"])
        lines.append(("המקורות מדווחים ערכים סותרים" if he else "Sources report conflicting values") + f" {refs}.")
    retrieval = max(s["retrieved_at"] for s in sources)[:10]
    lines.append(f"המקורות נבדקו לאחרונה ב־{retrieval} (UTC)." if he else f"Most recent source retrieval: {retrieval} (UTC).")
    lines.append("**מקורות**" if he else "**Sources**")
    links = []
    for source in sources:
        url = source["url"].replace("<", "%3C").replace(">", "%3E")
        links.append(f"- [{source['id']} · {literal(source['title'])}](<{url}>)")
    return "\n\n".join([*lines, "\n".join(links)])
