"""Render the inspector's projected fields into a self-contained, inert HTML snapshot."""

from base64 import b64encode
from hashlib import sha256
from html import escape
from math import isfinite
import re
import unicodedata

from .common import OUTPUT_LIMIT, InspectorError


_CODE = re.compile(r"[A-Za-z0-9_.-]{1,96}")
_RUN_REF = re.compile(r"run:[A-Za-z0-9_.\[\]-]{1,160}")
_EVENT_REF = re.compile(r"event:([1-9][0-9]{0,18})")
_CSS = """
body{margin:auto;max-width:72rem;padding:1.5rem;color:#172e38;background:#fff;font:1rem/1.55 system-ui,sans-serif}
main,section,header{margin-block:1.4rem}h1,h2,h3{line-height:1.24}h2{border-block-end:1px solid #abc;padding-block-end:.25rem}
dl{display:grid;grid-template-columns:minmax(9rem,auto) 1fr;gap:.35em 1.25em}dt,th{font-weight:600}
dd{margin:0}code{font: .9em ui-monospace,monospace}code,td,dd{overflow-wrap:anywhere}
table{border-collapse:collapse;width:100%}td,th{border-block-end:1px solid #ccd;padding:.4rem;text-align:start;vertical-align:top}
a{color:#075879}:target{outline:2px solid #9b5500;outline-offset:2px}ol,ul{padding-inline-start:1.6rem}
@media(max-width:48rem){body{padding:.65rem}dl{display:block}dd{margin-block-end:.5rem}.scroll{overflow:auto}}
"""
_STYLE_HASH = b64encode(sha256(_CSS.encode()).digest()).decode()
_CSP = f"default-src 'none'; style-src 'sha256-{_STYLE_HASH}'; base-uri 'none'; form-action 'none'"
# Unknown enum values are kept as isolated machine identifiers, never turned into prose or URLs.
_LABELS = {
    "completed": ("Completed", "הסתיים"), "pending": ("Pending", "ממתין"),
    "running": ("Running", "בביצוע"), "queued": ("Queued", "בתור"),
    "interrupted": ("Interrupted", "נקטע"), "cancelled": ("Cancelled", "בוטל"),
    "failed": ("Failed", "נכשל"), "passed": ("Passed", "עבר"),
    "denied": ("Denied", "נחסם"), "uncertain": ("Uncertain", "לא ודאי"),
    "unknown": ("Unknown", "לא ידוע"), "missing": ("Missing", "חסר"),
    "partial": ("Partial", "חלקי"), "recorded": ("Recorded", "מתועד"),
    "reported": ("Reported", "מדווח"), "unverified": ("Unverified", "ללא אימות"),
    "waiting_approval": ("Waiting for approval", "ממתין לאישור"),
    "budget_exhausted": ("Budget or model deadline reached", "התקציב או מועד המודל הגיעו לסיומם"),
    "verification": ("Verification", "אימות"), "execution": ("Execution", "ביצוע"),
    "waiting": ("Waiting", "המתנה"), "retry": ("Retry", "ניסיון חוזר"),
    "terminal": ("Terminal state", "מצב סופי"), "approval": ("Approval", "אישור"),
    "input_tokens": ("Input tokens", "טוקני קלט"), "output_tokens": ("Output tokens", "טוקני פלט"),
    "total_tokens": ("Total tokens", "סך הטוקנים"), "cost_usd": ("Reported inference cost", "עלות היסק מדווחת"),
    "elapsed_ms": ("Budget elapsed time", "זמן שנצבר במונה התקציב"),
    "calls": ("Call reservations", "הזמנות לקריאות"), "uncertain_calls": ("Uncertain calls", "קריאות לא ודאיות"),
    "reserved_tokens": ("Reserved tokens", "טוקנים שמורים"), "reserved_cost_usd": ("Reserved cost", "עלות שמורה"),
    "pending_calls": ("Pending calls", "קריאות ממתינות"), "tokens": ("tokens", "טוקנים"),
    "count": ("count", "כמות"), "simulated": ("Simulated", "מדומה"),
    "estimated": ("Estimated", "אומדן"), "provider": ("Provider", "ספק"), "model": ("Model", "מודל"),
    "node_id": ("Node", "צומת"), "attempt": ("Attempt", "ניסיון"), "stage": ("Stage", "שלב"),
    "tool": ("Tool", "כלי"), "outcome": ("Outcome", "תוצאה"), "method": ("Method", "שיטה"),
    "status": ("Status", "מצב"), "latency_ms": ("Latency (ms)", "השהיה (מ״ש)"),
    "duration_ms": ("Duration (ms)", "משך (מ״ש)"), "check_status": ("Check result", "תוצאת הבדיקה"),
    "source_sha256": ("Checked source SHA-256", "טביעת SHA-256 של המקור שנבדק"),
    "sequence": ("Action sequence", "מספר פעולה"), "diagnostic": ("Diagnostic", "אבחון"),
    "archive_sha256": ("Archived database SHA-256", "טביעת SHA-256 של מסד הנתונים בארכיון"),
    "project": ("Project", "פרויקט"), "conversation": ("Conversation", "שיחה"), "run_id": ("Run", "ריצה"),
    "tool_code_sha": ("Inspector code revision", "גרסת קוד כלי התחקור"),
    "run_code_sha": ("Relay code revision for this run", "גרסת קוד Relay של הריצה"),
    "captured_at": ("Captured at", "מועד הלכידה"), "analyzed_at": ("Analyzed at", "מועד הניתוח"),
}

_LABELS.update({
    "awaiting_approval": ("Awaiting approval", "ממתין לאישור"),
    "permission_denied": ("Permission denied", "הפעולה נחסמה בהרשאות"),
    "needs_review": ("Needs review", "דרושה סקירה"),
    "reported_failure": ("Reported as failing", "דווח שנכשלה"),
    "approval_declined": ("Approval declined", "האישור נדחה"),
    "approval_invalidated": ("Approval invalidated", "האישור בוטל עקב שינוי"),
    "calls_with_estimate_flag": ("Responses with a known estimate flag", "תגובות שתועד עבורן אם השימוש משוער"),
    "calls_estimated": ("Responses explicitly marked as estimated", "תגובות שהשימוש בהן סומן במפורש כמשוער"),
    "reported_pass": ("Reported as passing", "דווח שעבר"),
    "checked": ("Scoped check passed", "בדיקה בתחום המוצהר עברה"),
    "conflicting": ("Conflicting evidence", "ראיות סותרות"),
    "broker": ("Broker receipt", "קבלת המתווך"),
    "exact_checks": ("Exact checks", "בדיקות מדויקות"),
    "declared_cases": ("Declared test cases", "מקרי הבדיקה המוצהרים"),
    "mixed": ("Mixed verification methods", "שיטות אימות שונות"),
    "queue_ms": ("Total observed queue time", "סך זמני ההמתנה שנמדדו בתור"),
    "repository_actions": ("Repository action counter", "מונה פעולות המאגר"),
    "repository_model_calls": ("Repository model-call counter", "מונה קריאות המודל של המאגר"),
    "repository_repairs": ("Repository repair counter", "מונה התיקונים של המאגר"),
    "last_observation": ("Last recorded value", "הערך האחרון שנרשם"),
    "latency_scope": ("Latency scope", "תחום מדידת ההשהיה"),
    "returned_provider_attempt": ("Returning provider attempt", "הניסיון שהחזיר תשובה מהספק"),
    "gateway_request": ("Gateway request", "הבקשה לשער המודל"),
    "producer_reported": ("Producer-reported scope", "לפי דיווח הרכיב שרשם את האירוע"),
    "uncertain_coverage": ("Coverage affected by uncertain calls", "הכיסוי מושפע מקריאות שתוצאתן אינה ודאית"),
    "includes_estimates": ("Includes estimated usage", "כולל אומדני שימוש"),
    "repository_counters": ("Repository stage events", "אירועי שלבי המאגר"),
    "transport": ("Transport", "תעבורה"), "exit_code": ("Exit code", "קוד יציאה"),
    "error_code": ("Error code", "קוד שגיאה"), "base": ("Base fingerprint", "טביעת בסיס"),
    "candidate_revision": ("Candidate revision", "גרסת המועמד"),
    "arguments_sha256": ("Argument fingerprint", "טביעת הארגומנטים"),
    "actions": ("Actions", "פעולות"), "model_calls": ("Model calls", "קריאות מודל"),
    "repairs": ("Repairs", "תיקונים"), "tests": ("Test counts", "מוני בדיקות"),
    "commands": ("Commands", "פקודות"), "argv": ("Check command", "פקודת הבדיקה"),
    "mode": ("Mode", "מצב הפעלה"), "strategy": ("Strategy", "אסטרטגיה"),
    "strength": ("Strength", "רמת הפעלה"), "max_tokens": ("Token limit", "מגבלת טוקנים"),
    "dispatches": ("Run dispatches", "שליחות הריצה"), "limits": ("Limits", "מגבלות"),
    "timeout_seconds": ("Time allowance (s)", "מגבלת הזמן (שניות)"),
    "seconds": ("Seconds", "שניות"), "context_bytes": ("Context bytes", "גודל הקשר בבתים"),
    "failures": ("Failures", "כשלים"), "errors": ("Errors", "שגיאות"),
    "skipped": ("Skipped", "דולגו"), "expected_failures": ("Expected failures", "כשלים צפויים"),
    "unexpected_successes": ("Unexpected successes", "הצלחות בלתי צפויות"),
    "wall_ms": ("Elapsed wall time", "זמן קיר מתחילת הריצה לסופה"),
    "observed_model_calls": ("Model response events", "אירועי תגובת מודל"),
    "calls_with_latency_ms": ("Responses with recorded latency", "תגובות שזמן ההשהיה שלהן תועד"),
    "calls_with_cost_usd": ("Responses with recorded inference cost", "תגובות שעלות ההיסק שלהן תועדה"),
    "critical_path": ("Critical path", "הנתיב הקריטי"),
    "hardware_cost": ("Hardware and operating cost", "עלות חומרה ותפעול"),
    "quality_comparison": ("Quality compared with other runs", "איכות בהשוואה לריצות אחרות"),
    "clock_conflict": ("Inconsistent event timestamps", "חותמות זמן סותרות"),
    "dispatch_in_flight": ("A dispatch may still be in progress", "ייתכן שהפעולה שנשלחה עדיין מתבצעת"),
    "model_outcome": ("Outcome of one or more model calls", "תוצאתה של קריאת מודל אחת לפחות"),
    "ms": ("ms", "מ״ש"), "USD": ("USD", "דולר ארה״ב"), "events": ("events", "אירועים"),
    "event_utc": ("UTC bounds in the event log", "גבולות זמן UTC שנרשמו באירועים"),
    "run_ledger": ("Run budget ledger", "מוני התקציב של הריצה"),
    "event_pages": ("Stored run events", "אירועי ריצה שנשמרו"),
    "includes_reservations": ("Includes estimates for uncertain calls", "כולל אומדנים לקריאות לא ודאיות"),
    "observed": ("Observed", "נצפה"), "coverage": ("Coverage", "כיסוי"),
    "exact_text": ("Exact text check", "בדיקת טקסט מדויק"),
    "arithmetic": ("Arithmetic check", "בדיקה חשבונית"), "exact_anchors": ("Anchor check", "בדיקת עוגנים"),
    "planning": ("Planning", "תכנון"), "observation": ("Observation", "תצפית"),
    "correction": ("Correction", "תיקון"), "completion": ("Completion", "סיום"),
    "review": ("Review", "סקירה"), "interruption": ("Interruption", "הפסקה"),
    "failure": ("Failure", "כשל"), "cancellation": ("Cancellation", "ביטול"),
    "resume": ("Resumed", "חזרה לפעילות"), "approval_expired": ("Approval expired", "פג תוקף האישור"),
    "checkpoint": ("Checkpoint", "נקודת שמירה"), "model_response": ("Model response", "תגובת מודל"),
    "delivery": ("Delivery", "מסירה"), "answer_fragment": ("Answer fragment", "מקטע תשובה"),
    "answer_reset": ("Answer reset", "איפוס תשובה"),
    "attempt_scope": ("Attempt scope", "תחום הניסיון"),
    "node_lifetime": ("Node lifetime", "לאורך חיי הצומת"),
    "next_node_attempt": ("Next node attempt", "הניסיון הבא של הצומת"),
    "inner_retry": ("Retry within a step", "ניסיון חוזר בתוך שלב"),
    "model_stage": ("Model stage", "שלב המודל"),
    "action": ("Action", "פעולה"), "agent": ("Agent", "סוכן"),
    "ok": ("Check passed", "הבדיקה עברה"), "usage_estimated": ("Estimated usage", "שימוש משוער"),
    "tool_tree": ("Inspector working tree", "מצב עץ העבודה של כלי התחקור"),
    "run_code_sha_source": ("Run revision supplied by", "מקור גרסת קוד הריצה"),
    "captured_at_source": ("Capture time supplied by", "מקור מועד הלכידה"),
    "source": ("Input format", "פורמט המקור"), "archive_format": ("Archive version", "גרסת הארכיון"),
    "schema": ("Database schema version", "גרסת סכמת מסד הנתונים"),
    "adapter_version": ("Adapter version", "גרסת המתאם"),
    "unresolved_dispatch": ("Dispatch outcome is unresolved", "תוצאת הפעולה שנשלחה אינה ודאית"),
    "repeated_verification_failure": ("Repeated verification failure", "כשל אימות חוזר"),
    "missing_usage": ("Usage coverage is incomplete", "כיסוי נתוני השימוש חלקי"),
    "unresolved_dispatch.hypothesis": (
        "A dispatched operation may have finished without its receipt reaching this snapshot.",
        "ייתכן שהפעולה שנשלחה הסתיימה והקבלה לא הגיעה לצילום המצב."),
    "unresolved_dispatch.alternative": (
        "The worker may have stopped before the operation was carried out.",
        "ייתכן שהעובד נעצר לפני ביצוע הפעולה."),
    "unresolved_dispatch.experiment": (
        "Compare the dispatch identifiers with the receipts in an authorized completed snapshot.",
        "השוו את מזהי השליחה לקבלות בצילום מצב מאושר לאחר סיום הריצה."),
    "unresolved_dispatch.success_metric": (
        "Count dispatches whose outcome can be established from a matching receipt.",
        "ספרו את הפעולות שאפשר לקבוע את תוצאתן לפי קבלה תואמת."),
    "unresolved_dispatch.risk": (
        "Repeating an operation with an unknown outcome could duplicate its effects.",
        "ביצוע חוזר של פעולה שתוצאתה אינה ידועה עלול לשכפל את השפעותיה."),
    "repeated_verification_failure.hypothesis": (
        "Repeated checks on the same recorded source may be yielding no new evidence.",
        "ייתכן שבדיקות חוזרות על אותו מקור מתועד אינן מוסיפות ראיות."),
    "repeated_verification_failure.alternative": (
        "An intentional repeat may have tested an intermittent failure or a changed runtime.",
        "ייתכן שהחזרה הייתה מכוונת כדי לבדוק תקלה לסירוגין או שינוי בסביבת ההרצה."),
    "repeated_verification_failure.experiment": (
        "Inspect the two cited receipts and compare the check inputs and environment.",
        "בדקו את שתי הקבלות והשוו את הקלט וסביבת ההרצה של הבדיקה."),
    "repeated_verification_failure.success_metric": (
        "Count repeated failures with matching source, check definition and environment.",
        "ספרו כשלים חוזרים שבהם המקור, הגדרת הבדיקה וסביבת ההרצה תואמים."),
    "repeated_verification_failure.risk": (
        "A matching source alone can hide a changed or intermittent dependency.",
        "גם עם מקור זהה ייתכן שתלות השתנתה או פעלה לסירוגין."),
    "missing_usage.hypothesis": (
        "The snapshot may contain less accounting detail than the recorded model activity.",
        "ייתכן שהכיסוי החשבונאי בצילום המצב חלקי ביחס לפעילות המודל המתועדת."),
    "missing_usage.alternative": (
        "The snapshot may be partial, or this producer may emit different accounting fields.",
        "ייתכן שצילום המצב חלקי, או שהרכיב שרשם את האירועים שומר שדות חשבונאיים אחרים."),
    "missing_usage.experiment": (
        "Compare the run ledger with the fields on the cited calls from the same snapshot.",
        "השוו את מוני הריצה לשדות בקריאות המצוטטות מאותו צילום מצב."),
    "missing_usage.success_metric": (
        "Measure how many observed calls have usable usage fields against the number inspected.",
        "מדדו לכמה מהקריאות שנבדקו יש נתוני שימוש שמישים מתוך כלל הקריאות שנבדקו."),
    "missing_usage.risk": (
        "Estimates and missing receipts can make accounted usage differ from actual consumption.",
        "אומדנים וקבלות חסרות עלולים ליצור פער בין השימוש שנרשם לצריכה בפועל."),
})
for _finding in ("unresolved_dispatch", "repeated_verification_failure", "missing_usage"):
    _LABELS[_finding + ".next_check"] = _LABELS[_finding + ".experiment"]


# Display only the fixed fields selected for analysis; raw event detail and free text never appear.
_TIMELINE_FIELDS = (
    "status", "node_id", "agent", "attempt", "attempt_scope", "stage", "sequence", "action", "tool", "outcome", "check_status",
    "diagnostic", "source_sha256", "provider", "model", "simulated", "estimated",
    "input_tokens", "output_tokens", "cost_usd", "latency_ms", "duration_ms", "usage_estimated", "ok",
    "transport", "exit_code", "base", "candidate_revision", "arguments_sha256", "error_code",
    "actions", "model_calls", "repairs", "latency_scope",
)
_SOURCE_FIELDS = (
    "project", "conversation", "run_id", "captured_at", "captured_at_source", "analyzed_at",
    "tool_code_sha", "tool_tree", "run_code_sha", "run_code_sha_source", "source", "archive_format",
    "schema", "adapter_version", "archive_sha256",
)
_RECOMMENDATION_FIELDS = {
    "hypothesis": ("Hypothesis", "השערה"), "alternative": ("Alternative explanation", "הסבר חלופי"),
    "experiment": ("Manual experiment", "ניסוי ידני"), "success_metric": ("Success measure", "מדד הצלחה"),
    "risk": ("Risk", "סיכון"),
}


def _code(value):
    """Isolate mixed direction text and make invisible controls visible before HTML escaping."""
    clean = "".join(
        f"U+{ord(c):04X}" if unicodedata.category(c) in {"Cf", "Cc", "Cs"} else c
        for c in str(value)[:256]
    )
    return '<bdi dir="ltr"><code>' + escape(clean) + '</code></bdi>'


def guidance_text(report: dict, lang: str) -> dict:
    """Add human-readable experimental guidance without duplicating large evidence lists."""
    if lang not in {"he", "en"}:
        raise InspectorError("unsupported report language")
    index = 1 if lang == "he" else 0

    def words(code):
        return _LABELS.get(code, _LABELS["unknown"])[index]

    findings = []
    for pos, finding in enumerate(report.get("findings", [])):
        findings.append({
            "title": words(finding.get("code")), "alternative": words(finding.get("alternative")),
            "next_check": words(finding.get("next_check")), "evidence_pointer": f"/findings/{pos}/evidence",
        })
    rec = report.get("recommendation")
    guidance = None
    if rec:
        guidance = {"title": words(rec.get("code")), "evidence_pointer": "/recommendation/evidence"}
        guidance.update({key: words(rec.get(key)) for key in _RECOMMENDATION_FIELDS})
    return {"language": lang, "findings": findings, "recommendation": guidance}


def render_html(report: dict, lang: str) -> str:
    """Render the version-1 projected report. All navigation stays inside the document."""
    if (lang not in {"en", "he"} or type(report.get("version")) is not int
            or report["version"] != 1 or report.get("snapshot") is not True):
        raise InspectorError("unsupported HTML report version or language")
    he = lang == "he"

    def t(en, hebrew):
        return hebrew if he else en

    def label(key):
        if isinstance(key, str) and key in _LABELS:
            return t(*_LABELS[key])
        if isinstance(key, str) and _CODE.fullmatch(key):
            return _code(key)
        return t("Unknown", "לא ידוע")

    def value(v):
        if v is None:
            return label("unknown")
        if type(v) is bool:
            return t("Yes", "כן") if v else t("No", "לא")
        if type(v) in {int, float}:
            return _code(v) if type(v) is int or isfinite(v) else label("unknown")
        if isinstance(v, str):
            return _code(v)
        return label("unknown")

    title = "Relay Run Inspector"
    parts = [
        f'<!doctype html><html lang="{lang}" dir="{"rtl" if he else "ltr"}"><head><meta charset="utf-8">',
        '<meta http-equiv="Content-Security-Policy" content="' + escape(_CSP, quote=True) + '">',
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>' + title +
        '</title><style>' + _CSS + '</style></head><body><main><header><h1>' + title + '</h1><p><strong>' +
        t("Offline snapshot", "צילום מצב אופליין") + '</strong></p></header>',
    ]
    timeline = report.get("timeline", [])
    event_ids = {row["id"] for row in timeline if type(row.get("id")) is int}
    run_fields = set()
    cited = set()
    engineering_marker = "engineering_conversation_runs:run_id"

    def refs(items):
        if isinstance(items, str):
            items = [items]
        out = []
        distinct = list(dict.fromkeys(items or ()))
        # Large aggregates can cite thousands of events. Keep representative links in
        # this view and the complete list in the accompanying JSON.
        shown = distinct if len(distinct) <= 8 else distinct[:4] + distinct[-4:]
        for ref in shown:
            if not isinstance(ref, str):
                continue
            match = _EVENT_REF.fullmatch(ref)
            if match and int(match[1]) in event_ids:
                cited.add(int(match[1]))
                anchor = "e-" + match[1]
            elif ref == engineering_marker:
                run_fields.add(ref)
                anchor = "engineering-marker"
            elif _RUN_REF.fullmatch(ref):
                run_fields.add(ref)
                anchor = "r-" + ref[4:]
            else:
                # An unresolved source must never become a misleading link.
                out.append(t("Source unavailable", "המקור אינו זמין"))
                continue
            out.append('<a href="#' + anchor + '">' + _code(ref) + '</a>')
        if len(shown) < len(distinct):
            out.append(t("Further references in report.json", "הפניות נוספות בקובץ report.json") +
                       " · " + _code(len(distinct) - len(shown)))
        return " ".join(out)

    def counters(fields, keys):
        return " · ".join(label(k) + " " + value(fields[k]) for k in keys
                          if isinstance(fields, dict) and type(fields.get(k)) is int)

    def facts(rows):
        return "<dl>" + "".join("<dt>" + name + "</dt><dd>" + val + "</dd>" for name, val in rows) + "</dl>"

    def table(headers, rows):
        return ('<div class="scroll"><table><thead><tr>' +
                "".join('<th scope="col">' + h + '</th>' for h in headers) +
                '</tr></thead><tbody>' + rows + '</tbody></table></div>')

    def cells(*columns):
        return "".join("<td>" + cell + "</td>" for cell in columns)

    v = report.get("verification", {})
    outcome = report.get("outcome", {})
    parts.append("<section><h2>" + t("Run summary", "סיכום הריצה") + "</h2>")
    unknowns = report.get("unknowns", [])
    scoped_check = v.get("last_repository_check")
    summary = [
        (t("Recorded state", "מצב הריצה שנרשם"), label(report.get("status")) + " " + refs(outcome.get("evidence"))),
        (t("Outcome", "תוצאה"), label(outcome.get("classification")) +
         (" · " + value(outcome["error_code"]) if outcome.get("error_code") else "")),
        (t("Verification", "אימות"), label(v.get("status")) +
         (" · " + label(v["method"]) if v.get("method") not in {None, "unknown"} else "") + " " + refs(v.get("evidence"))),
        (t("Unknowns", "מה לא ידוע"), " · ".join(label(u) for u in unknowns) or t("None listed", "לא נרשמו חוסרים")),
    ]
    if scoped_check:
        summary.insert(3, (t("Last repository check", "בדיקת המאגר האחרונה"),
                           label(scoped_check.get("status")) + " · " + value(scoped_check.get("source_sha256")) +
                           " " + refs(scoped_check.get("evidence"))))
    parts.append(facts(summary))
    guidance = guidance_text(report, lang)
    rec = guidance["recommendation"]
    parts.append("<h3>" + t("What to check next", "מה כדאי לבדוק עכשיו") + "</h3>")
    if rec:
        parts.append("<p><strong>" + escape(rec["title"]) + "</strong></p>")
        parts.append(facts([(t(*name), escape(rec[key])) for key, name in _RECOMMENDATION_FIELDS.items()] +
                           [(t("Evidence", "ראיות"), refs(report["recommendation"].get("evidence")))]))
    else:
        parts.append("<p>" + t("The captured evidence does not identify a specific experiment.",
                               "הראיות שנלכדו אינן מצביעות על ניסוי מסוים.") + "</p>")
    parts.append("</section>")

    parts.append("<section><h2>" + t("Measurements", "מדידות") + "</h2><p>" +
                 t("Wall time uses the recorded queue and terminal events. Budget time accumulates across active dispatches. "
                   "Individual operations can overlap. Reported USD covers inference accounting. Host operating costs are unknown.",
                   "זמן הקיר מחושב מאירוע התור ועד האירוע הסופי. מונה התקציב צובר זמן במהלך הביצוע. "
                   "פעולות בודדות עשויות לחפוף. העלות בדולרים משקפת את רישום ההיסק. עלויות הפעלת המארח אינן ידועות.") +
                 "</p>")
    metric_rows = []
    for key, metric in report.get("metrics", {}).items():
        coverage = label(metric.get("coverage"))
        if "denominator" in metric:
            denom_label = t("response events", "אירועי תגובה")
            if key == "observed_model_calls":
                denom_label = t("call reservations", "הזמנות לקריאות")
            elif key == "calls_estimated":
                denom_label = t("responses with known estimate flags", "תגובות שידוע אם השימוש בהן משוער")
            coverage += " · " + t("out of ", "מתוך ") + value(metric["denominator"]) + " " + denom_label
        unit = t("calls", "קריאות") if metric.get("unit") == "calls" else label(metric.get("unit"))
        metric_rows.append("<tr>" + cells(label(key), value(metric.get("value")), unit,
                                           label(metric.get("source")), coverage, refs(metric.get("evidence"))) + "</tr>")
    parts.append(table([t("Measure", "מדד"), t("Value", "ערך"), t("Unit", "יחידה"), t("Source", "מקור"),
                        t("Coverage", "כיסוי"), t("Evidence", "ראיות")], "".join(metric_rows)))
    parts.append("</section>")

    overlap = report.get("overlap") or {}
    spans = report.get("node_recorded_spans", [])
    if spans:
        parts.append("<section><h2>" + t("Node intervals", "פרקי זמן של צמתים") + "</h2><p>")
        if overlap.get("observed"):
            parts.append(t("Recorded node intervals overlap.", "תועדו פרקי זמן חופפים של צמתים.") +
                         " " + refs(overlap.get("evidence")))
        else:
            parts.append(t("No overlap was observed among the paired intervals.",
                           "לא נצפתה חפיפה בפרקי הזמן שנמצאו להם אירוע פתיחה ואירוע סיום תואמים."))
        parts.append("</p>")
        rows = ("<tr>" + cells(value(span.get("node_id")), value(span.get("attempt")),
                               value(span.get("duration_ms")), refs(span.get("evidence"))) + "</tr>"
                for span in spans[:32])
        parts.append(table([t("Node", "צומת"), t("Attempt", "ניסיון"), t("Duration (ms)", "משך (מ״ש)"),
                            t("Boundaries", "אירועי גבול")], "".join(rows)))
        if len(spans) > 32:
            parts.append("<p>" + t("Additional node intervals in report.json", "פרקי זמן נוספים בקובץ report.json") +
                         " · " + value(len(spans) - 32) + "</p>")
        parts.append("</section>")

    if scoped_check:
        parts.append("<section><h2>" + t("Scope of the last repository check", "תחום בדיקת המאגר האחרונה") + "</h2>")
        rows = [(t("Receipt result", "תוצאה בקבלה"), label(scoped_check.get("reported_status"))),
                (t("Inspector assessment", "פירוש כלי התחקור"), label(scoped_check.get("status")))]
        rows += [(label(k), value(scoped_check[k])) for k in
                 ("source_sha256", "base", "candidate_revision", "sequence", "arguments_sha256", "exit_code")
                 if scoped_check.get(k) is not None]
        tests = counters(scoped_check.get("tests"), ("run", "failures", "errors", "skipped",
                                                      "expected_failures", "unexpected_successes"))
        if tests:
            rows.append((label("tests"), tests))
        rows.append((t("Evidence", "ראיות"), refs(scoped_check.get("evidence"))))
        parts.append(facts(rows) + "</section>")
    criteria = v.get("criteria", [])
    bound_source = v.get("source_sha256") or v.get("delivered_source_sha256")
    if bound_source:
        parts.append("<p>" + t("Source fingerprint cited by verification", "טביעת המקור שהאימות מפנה אליה") +
                     " · " + value(bound_source) + "</p>")
    if criteria:
        parts.append("<section><h2>" + t("Verification criteria", "קריטריוני אימות") + "</h2>")
        rows = ("<tr>" + cells(value(c.get("id")), label(c.get("status")), label(c.get("method")),
                                refs(c.get("evidence"))) + "</tr>" for c in criteria)
        parts.append(table([t("Criterion", "קריטריון"), t("Result", "תוצאה"), t("Method", "שיטה"),
                            t("Evidence", "ראיות")], "".join(rows)) + "</section>")
    findings = report.get("findings", [])
    if findings:
        parts.append("<section><h2>" + t("Findings", "ממצאים") + "</h2><ol>")
        for f, description in zip(findings, guidance["findings"], strict=True):
            parts.append("<li><strong>" + escape(description["title"]) + "</strong>" + facts([
                (t("Recorded count", "כמות שנרשמה"), value(f.get("count"))),
                (t("Evidence", "ראיות"), refs(f.get("evidence"))),
                (t("Alternative explanation", "הסבר חלופי"), escape(description["alternative"])),
                (t("Next check", "בדיקת המשך"), escape(description["next_check"])),
            ]) + "</li>")
        parts.append("</ol></section>")

    parts.append("<section><h2>" + t("Snapshot source", "מקור צילום המצב") + "</h2>")
    provenance = report.get("provenance", {})
    parts.append(facts([(label(k), value(provenance.get(k))) for k in _SOURCE_FIELDS]))
    context = report.get("run_context") or {}
    if context:
        context_rows = [(label(k), value(context[k])) for k in
                        ("mode", "strategy", "strength", "max_tokens", "dispatches", "timeout_seconds") if k in context]
        limits = counters(context.get("limits"), ("actions", "model_calls", "repairs", "tokens", "seconds", "context_bytes"))
        if limits:
            context_rows.append((label("limits"), limits))
        context_rows.append((t("Evidence", "ראיות"), refs(context.get("evidence"))))
        parts.append("<h3>" + t("Recorded run configuration", "תצורת הריצה שנרשמה") + "</h3>" + facts(context_rows))
    if run_fields:
        parts.append("<h3>" + t("Run record fields", "שדות מרשומת הריצה") + "</h3><p>" +
                     t("Each run: reference identifies a column or JSON field in the selected conversation_runs row.",
                       "הפניה המתחילה ב־run: מצביעה על עמודה או על שדה JSON ברשומת הריצה בטבלת conversation_runs.") + "</p><ul>")
        for ref in sorted(run_fields):
            if ref == engineering_marker:
                parts.append('<li id="engineering-marker">' + _code(ref) + " · " +
                             t("Engineering marker row for the selected run", "רשומת סימון ההנדסה של הריצה שנבחרה") + "</li>")
            else:
                parts.append('<li id="r-' + ref[4:] + '">' + _code(ref) + "</li>")
        parts.append("</ul>")
    parts.append("</section>")

    parts.append("<section><h2>" + t("Recorded events", "אירועים מתועדים") + "</h2><p>" +
                 t("Event IDs show recording order. A gap between timestamps is not a measured action duration.",
                   "מזהי האירועים משקפים את סדר הרישום. פער בין חותמות זמן עשוי לכלול כמה פעולות או זמן המתנה.") +
                 "</p>")
    headers = [t("Event ID", "מזהה אירוע"), t("Recorded at", "מועד רישום"), t("Kind", "סוג"),
               t("Phase", "שלב"), t("Recorded fields", "שדות מתועדים")]
    rows = []
    for row in timeline:
        eid = row.get("id")
        if type(eid) is not int or eid <= 0:
            raise InspectorError("invalid projected event ID")
        details = " · ".join(label(k) + " " + (label(row[k]) if k in {"attempt_scope", "latency_scope"} else value(row[k]))
                             for k in _TIMELINE_FIELDS if k in row)
        extras = []
        if row.get("argv"):
            extras.append(label("argv") + " " + _code(" ".join(row["argv"])))
        tests = counters(row.get("tests"), ("run", "failures", "errors", "skipped", "expected_failures", "unexpected_successes"))
        if tests:
            extras.append(label("tests") + " · " + tests)
        for number, cmd in enumerate(row.get("commands", []), start=1):
            extras.append(label("commands") + " " + value(number) + " · " + counters(cmd, ("duration_ms", "exit_code")))
        details = " · ".join(detail for detail in (details, *extras) if detail)
        html = (f'<tr id="e-{eid}">' + cells(_code(eid), value(row.get("created_at")), label(row.get("kind")),
                                             label(row.get("phase")), details) + "</tr>")
        rows.append((eid, html))
    suffix = "</section></main></body></html>"
    allowance = OUTPUT_LIMIT - len(("".join(parts) + table(headers, "") + suffix).encode("utf-8")) - 512
    keep = set(cited)
    for eid, html in rows:
        if eid in cited:
            allowance -= len(html.encode("utf-8"))
    if allowance < 0:
        raise InspectorError("cited evidence exceeds the HTML output limit")
    for eid, html in rows:
        if eid not in cited:
            size = len(html.encode("utf-8"))
            if size <= allowance:
                allowance -= size
                keep.add(eid)
    omitted = len(rows) - len(keep)
    if omitted:
        parts.append("<p>" + t("Additional events in the JSON report", "אירועים נוספים בדוח JSON") +
                     " · " + _code(omitted) + "</p>")
    parts.append(table(headers, "".join(html for eid, html in rows if eid in keep)) + suffix)
    result = "".join(parts)
    if len(result.encode("utf-8")) > OUTPUT_LIMIT:
        raise InspectorError("HTML report exceeds the output limit")
    return result
