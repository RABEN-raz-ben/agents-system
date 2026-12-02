"""Read a bounded plain-text extract for one Wikipedia search result."""

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import re
import unicodedata
from urllib.parse import quote, unquote, urlencode, urlsplit

from .adapter_support import clean_text, http_request, json_response
from .net import host_of, public_resource_host
from .research_destinations import wiki_endpoint
from .research_links import MAX_LINKS, linked_url
from .sdk import IntegrationError
from .source_routes import fallback_query


_EXTRACT_CHARS = 1200
_RESEARCH_EXTRACT_CHARS = 6000
_FULL_TEXT_CHARS = 96_000
_FULL_RESPONSE_BYTES = 192_000


# Wikimedia's API expects an identifiable client with a public contact address.
WIKIMEDIA_USER_AGENT = "RelayWorkbench/1.0 (+https://github.com/RABEN-raz-ben/agents-system)"

_RATE_LIMIT = ("wikimedia_rate_limited", "Wikimedia rate-limited this request.")
WIKIMEDIA_STATUS_ERRORS = {429: _RATE_LIMIT}


def wikimedia_json(response):
    """MediaWiki can report a failed API operation inside an HTTP 200 envelope."""
    data = json_response(response)
    if not isinstance(data, dict) or not (data.get("error") or data.get("errors")):
        return data
    errors = [data["error"]] if "error" in data else data.get("errors")
    if not isinstance(errors, list):
        errors = []
    codes = {item["code"] for item in errors[:16] if isinstance(item, dict) and isinstance(item.get("code"), str)}
    if "ratelimited" in codes:
        raise IntegrationError(*_RATE_LIMIT)
    if codes & {"maxlag", "readonly", "cirrussearch-too-busy", "cirrussearch-backend-error"}:
        raise IntegrationError("wikimedia_busy", "Wikimedia temporarily could not serve this request.")
    raise IntegrationError("wikimedia_api_error", "Wikimedia returned an API error.")


_HEBREW_TOPIC_PREFIX = re.compile(
    r"^(?:(?:איך|כיצד|מדוע|למה) (?:עובד(?:ת|ים|ות)?|פועל(?:ת|ים|ות)?|נוצר(?:ת|ים|ות)?|"
    r"מתרחש(?:ת|ים|ות)?)|(?:איפה|היכן|מתי) (?:נמצא(?:ת|ים|ות)?|נער(?:ך|כה|כו)|התקיי(?:ם|מה|מו)|התרחש(?:ה|ו)?|הוקמ[הו]|הוקם|נוסד(?:ה|ו)?)|"
    r"(?:מה|מי) (?:הוא|היא|הם|הן|זאת)|מה[וי]|מהם|מהן|מיהו|מיהי|מדוע|למה)\s+")
_HEBREW_CAUSE = re.compile(r"^(?:מה גורם|מה הסיבה|מהן הסיבות) ל(?=[א-ת]{2})")
_HEBREW_REQUEST = re.compile(r"^(?:אפשר|תוכל|תוכלי) להסביר(?: לי)?\s+")


def search_topic(value):
    """Keep topical words and qualifiers; only the outbound index query is shortened."""
    original = fallback_query(value)
    topic = _HEBREW_REQUEST.sub("", original)
    topic = _HEBREW_CAUSE.sub("", topic)
    topic = _HEBREW_TOPIC_PREFIX.sub("", topic)
    return re.sub(r"^how (?:does|do) (.+) work$", r"\1", topic, flags=re.I).strip() or original


def _title_key(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().replace("_", " ").split())


def exact_topic(title, subject):
    """Only normalize the question as a question: a quoted or qualified title is distinct."""
    return bool(title) and _title_key(title) == _title_key(search_topic(subject))


def select_results(items, subject):
    """Use the exact article when present; preserve the search order for open questions."""
    for item in items:
        if exact_topic(item["title"], subject):
            return [item]
    return items


def longer_read(items, question_words, language):
    def match_count(item):
        title_words = set(re.findall(r"[^\W_]+", item["title"].casefold()))
        overlap = len(question_words & title_words)
        # A compound species or person's name may share one inflected Hebrew
        # noun with a broad question. Keep the index's ordering for weak matches.
        if language == "he" and len(title_words) > 1 and overlap < 2:
            return 0
        return overlap

    return max(items, key=match_count)


def causal_excerpt(text, question, limit=900):
    """Prefer a passage explaining a Hebrew why-question over one merely naming the subject."""
    if not re.match(r"^(?:מדוע|למה|מה גורם|מה הסיבה|מהן הסיבות)\s", question):
        return None
    subject = set(re.findall(r"[א-ת]{2,}", search_topic(question)))
    best = None
    best_score = 0
    for line in text.splitlines():
        line = line.strip()
        if not 45 <= len(line) <= limit or not re.search(
                r"(?:נגר[םמ]|נובע|כתוצאה|משום ש|מפני ש|בגלל|בעקבות|עקב|אחראי|מקור[ום] ב)", line):
            continue
        words = set(re.findall(r"[א-ת]{2,}", line))
        overlap = sum(any(prefix + word in words for prefix in ("", "ה", "וה", "ו", "ב", "ל")) for word in subject)
        if overlap > best_score:
            best, best_score = line, overlap
    return best


def publisher_score(topic, english_title, source):
    """Rank the fetched passage and publisher title against locally known topic names."""
    def words(text):
        return " ".join(re.findall(r"[^\W_]+(?:[+#]+)?", unicodedata.normalize("NFKC", text).casefold()))

    title = " " + words(source.get("title", "")) + " "
    body = " " + words(source.get("excerpt", source.get("text", ""))[:12_000]) + " "
    score = 0
    for name in (topic, english_title):
        if not name or not (phrase := words(name)):
            continue
        # Bound Hebrew prepositions attach to the first word, e.g. בים המלח.
        # Match the whole multiword name in order. Keep single words and names
        # in other scripts literal so a near namesake cannot satisfy the check.
        prefix = r"(?:ו?[בכלמ]|ו)?" if " " in phrase and re.match(r"[א-ת]", phrase) else ""
        pattern = re.compile(r"(?<!\S)" + prefix + re.escape(phrase) + r"(?!\S)")
        count = len(pattern.findall(body))
        if count:
            score = max(score, 4 * bool(pattern.search(title)) + 2 + min(count, 3))
    return score


def _english_title(rows):
    # lllang and lllimit request exactly one English title in the article response.
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    title = rows[0].get("title")
    if (rows[0].get("lang") != "en" or not isinstance(title, str) or not 1 <= len(title) <= 240
            or not title.isprintable() or clean_text(title, 240) != title
            or not re.search(r"[A-Za-z]", title) or any(char in title for char in "#|[]{}<>")):
        return None
    return title


def _references(article_url, article_title, rows, english_title=None):
    if not isinstance(rows, list):
        return []
    links = []
    seen = {article_url}
    for row in rows[:MAX_LINKS]:
        if not isinstance(row, dict):
            continue
        url = linked_url("", row.get("url"), public_resource_host)
        if url and url not in seen:
            # MediaWiki returns URLs without citation titles. Keep the parent
            # topic and publisher available to the frontier as navigation hints.
            label = f"External reference · {host_of(url)} · {article_title}"
            links.append({"url": url, "title": label.encode()[:200].decode(errors="ignore")})
            seen.add(url)
    if english_title:
        # English URLs often name the topic in their path or publisher domain.
        # The alias ranks existing references locally, including for Hebrew queries.
        words = set(re.findall(r"[a-z0-9]+", english_title.casefold())) - {"a", "an", "the", "of", "in", "and"}

        def overlap(link):
            target = urlsplit(link["url"])
            publisher_path = target.hostname + " " + unquote(target.path)
            return len(words.intersection(re.findall(r"[a-z0-9]+", publisher_path.casefold())))

        links.sort(key=overlap, reverse=True)
    return links


async def read(language, item, capability, transport, activity, *, include_links=False, full_text=False):
    endpoint = wiki_endpoint(language)
    host = host_of(endpoint)
    title = item["title"]
    if (not isinstance(title, str) or not 1 <= len(title) <= 240 or not title.isprintable()
            or clean_text(title, 240) != title or any(char in title for char in "#|[]{}<>")):
        raise IntegrationError("invalid_response", "The search result had an invalid Wikipedia title")
    url = f"https://{host}/wiki/" + quote(title.replace(" ", "_"), safe="()")
    if item["url"] != url:
        raise IntegrationError("invalid_response", "The Wikipedia article did not match the selected result")
    pageid = item.get("pageid")
    if full_text and (include_links or type(pageid) is not int or pageid <= 0):
        raise IntegrationError("invalid_arguments", "A longer read requires the previously retrieved Wikipedia page ID")
    max_bytes = 32_768
    params = {
        "action": "query", "format": "json", "formatversion": 2, "prop": "extracts",
        "explaintext": 1, "titles": title,
    }
    if full_text:
        length = _FULL_TEXT_CHARS
        max_bytes = _FULL_RESPONSE_BYTES
    elif include_links:
        length = _RESEARCH_EXTRACT_CHARS
        params.update(prop="extracts|extlinks", exintro=1, ellimit=MAX_LINKS, elprotocol="https")
        if language == "he":
            params.update(prop="extracts|extlinks|langlinks", lllang="en", lllimit=1)
    else:
        length = _EXTRACT_CHARS
        params["exchars"] = length
    request_url = endpoint + "?" + urlencode(params)
    if activity:
        activity("fetch", host)
    response = await http_request(transport, replace(capability, destinations=(host,), max_bytes=max_bytes),
                                  "GET", request_url, headers={"Accept": "application/json", "User-Agent": WIKIMEDIA_USER_AGENT},
                                  status_errors=WIKIMEDIA_STATUS_ERRORS)
    if len(response.body) > max_bytes:
        raise IntegrationError("invalid_response", "The Wikipedia article exceeded the approved response size")
    if response.headers.get("content-type", "").partition(";")[0].lower().strip() != "application/json":
        raise IntegrationError("invalid_response", "Wikipedia did not return an article extract")
    payload = wikimedia_json(response)
    try:
        pages = payload["query"]["pages"]
        if type(pages) is not list or len(pages) != 1:
            raise ValueError
        page = pages[0]
        if (page["title"] != title or type(page["pageid"]) is not int or page["pageid"] <= 0
                or (full_text and page["pageid"] != pageid)
                or type(page["ns"]) is not int or page["ns"] != 0 or "missing" in page):
            raise ValueError
        cleaned = clean_text(page["extract"], length + 1)
        text = cleaned[:length].strip()
        if not text:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise IntegrationError("invalid_response", "Wikipedia returned no matching readable article") from None
    source = {
        "url": url, "title": title, "pageid": page["pageid"], "text": text,
        "truncated": not full_text or len(cleaned) > length,
        "sha256": hashlib.sha256(response.body).hexdigest(),
        "retrieved_at": datetime.now(timezone.utc).isoformat(), "media_type": "application/json",
    }
    if include_links:
        alias = _english_title(page.get("langlinks")) if language == "he" else None
        source["links"] = _references(url, title, page.get("extlinks"), alias)
        if alias:
            source["english_title"] = alias
    return source
