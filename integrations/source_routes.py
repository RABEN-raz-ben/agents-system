"""Deterministic discovery hints for approved, public research questions."""

import re


# These vendor-maintained overview documents can be read as bounded plain text.
# Only a fixed URL from this table may be selected by a product match.
_CODING_TOOLS = (
    (r"codex|קודקס", "openai/codex"),
    (r"claude\s+code|קלוד\s+קוד", "anthropics/claude-code"),
    (r"(?:github\s+copilot|גיטהאב\s+קופיילוט)(?:\s+cli)?", "github/copilot-cli"),
    (r"gemini\s+cli|ג[׳']?מיני\s+cli", "google-gemini/gemini-cli"),
)
_ALTERNATIVES = re.compile(
    r"\b(?:alternatives?|competitors?|rivals?|substitutes?|similar\s+to|"
    r"[וה]?(?:מתחר(?:ה|ים|ות)|חלופ(?:ה|ות)|תחלי(?:ף|פים)|אלטרנטיב(?:ה|ות)))\b", re.I)
_COMPARE = re.compile(r"\b(?:compar(?:e|ison)|versus|vs|השוואה|השווה|השווי)\b", re.I)
_OTHER_CODEX = re.compile(r"\b(?:alimentarius|manuscript|sinaiticus|vaticanus|leicester)\b|כתב יד|קודקס המזון", re.I)
_QUESTION_PREFIX = re.compile(
    r"^(?:(?:please|can you|could you|tell me|find me|"
    r"search (?:for|(?:the web|the internet|online) for)|look up|information (?:on|about)|"
    r"what (?:is|are)|who (?:is|are)|"
    r"בבקשה|אתה יכול|אפשר בבקשה|(?:ת?מצא|ת?חפש)(?: לי)?(?: באינטרנט| ברשת)?|מידע על|מה זה(?: אומר)?)"
    r"\s+)+", re.I)


def official_sources(query):
    """Select exact vendor documents for coding-tool alternatives or a named comparison."""
    if _OTHER_CODEX.search(query):
        return ()
    alternatives = _ALTERNATIVES.search(query)
    if not alternatives and not _COMPARE.search(query):
        return ()
    matches = {
        repo for pattern, repo in _CODING_TOOLS
        if re.search(rf"(?<!\w)[ולבהמ]?(?:{pattern})(?!\w)", query, re.I)
    }
    if not matches or (len(matches) == 1 and not alternatives):
        return ()
    # A named comparison needs the requested products. A request for alternatives
    # to one product needs candidates other than the one the operator already knows.
    selected = matches if len(matches) > 1 else {repo for _, repo in _CODING_TOOLS} - matches
    return tuple(
        f"https://raw.githubusercontent.com/{repo}/main/README.md"
        for _, repo in _CODING_TOOLS
        if repo in selected
    )


def fallback_query(query):
    """Remove conversational prefixes while preserving names, qualifiers and other scripts."""
    stripped = query.strip().rstrip(" ?!؟")
    return _QUESTION_PREFIX.sub("", stripped).strip() or query.strip()
