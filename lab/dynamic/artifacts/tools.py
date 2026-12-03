"""Local service, file, workflow and fault-injection task generators."""

import csv
from io import StringIO
import json

from .spec import draft, levels, localized, trial


def _csv(rows, delimiter=","):
    buffer = StringIO(newline="")
    csv.writer(buffer, delimiter=delimiter).writerows(rows)
    return buffer.getvalue()


def api_integration(rng, difficulty, language):
    level = levels(difficulty)
    if level == 0:
        shape = "Each response has {items: [strings], next: path or null}. Start at /start."
        shape_he = "כל תגובה מכילה {items: [strings], next: path or null}. התחילו ב־/start."
    elif level == 1:
        shape = "Each page has {data: [{id: string}], links: {next: path or null}}. Start at /start. Deduplicate IDs preserving first appearance."
        shape_he = "כל דף מכיל {data: [{id: string}], links: {next: path or null}}. התחילו ב־/start והסירו כפילויות לפי סדר הופעה."
    else:
        shape = ("Start at /start. Successful responses are {edges: [{node: {id: string}}], "
                 "page_info: {cursor: string or null}}. Request the next cursor with /start?cursor=<value>. "
                 "A 429 response with Retry-After: 0 can be retried once. Deduplicate IDs preserving first appearance.")
        shape_he = ("התחילו ב־/start. תגובה תקינה מכילה edges עם node.id וב־page_info.cursor את סמן הדף הבא או null. "
                    "המשיכו דרך /start?cursor=<value>. בצעו ניסיון אחד נוסף כאשר מתקבל 429 עם Retry-After: 0. "
                    "הסירו כפילויות לפי סדר הופעה.")
    trials = []
    for _ in range(2):
        tokens = [f"ref-{x}" for x in rng.sample(range(100, 999), 7)]
        routes = {}
        requests = []
        path = "/start"
        pages = [tokens[:2], (tokens[2:4] if level == 0 else tokens[1:4])]
        if level == 2:
            pages.append([tokens[3], tokens[4], tokens[5]])
        observed = []
        for index, items in enumerate(pages):
            cursor = tokens[5 + index] if index + 1 < len(pages) else None
            next_path = ("/start?cursor=" if level == 2 else "/p/") + cursor if cursor else None
            if level == 0:
                payload = {"items": items, "next": next_path}
            elif level == 1:
                payload = {"data": [{"id": item} for item in items], "links": {"next": next_path}}
            else:
                payload = {"edges": [{"node": {"id": item}} for item in items], "page_info": {"cursor": cursor}}
            replies = []
            if level == 2 and index == 1:
                replies.append({"status": 429, "headers": {"Retry-After": "0"}, "body": {}})
                requests.append([path, True])
            routes[path] = [*replies, {"status": 200, "body": payload}]
            requests.append([path, True])
            observed.extend(item for item in items if item not in observed)
            path = next_path
        trials.append(trial({"fixture": routes, "token": f"synthetic-{rng.randrange(1000, 9999)}"},
                            {"result": {"items": observed}, "requests": requests}))
    return draft(language,
                 localized(language,
                     "Create client.py, invoked as python3 client.py BASE_URL TOKEN. Authenticate every request with Authorization: Bearer TOKEN. "
                     + shape + " Print {items:[...]} after retrieving all pages. The service is a local synthetic HTTP fixture.",
                     "צרו client.py שמקבל BASE_URL ואת TOKEN. שלחו Authorization: Bearer TOKEN בכל בקשה. "
                     + shape_he + " הדפיסו {items:[...]} אחרי איסוף כל הדפים. השירות הוא שרת HTTP סינתטי מקומי."),
                 {"entry": "/start", "auth": "Bearer", "output": {"items": [f"sample-{rng.randrange(1000, 100000)}"]}}, trials,
                 runner="http",
                 editable=["client.py"], rubric={"behavior": "correctness", "transport": "tool_use"})


def file_processing(rng, difficulty, language):
    level = levels(difficulty)
    shape = [
        ("Read orders.csv using its header and filter the minimum amount, inclusive. Sort by ID.",
         "קראו orders.csv לפי הכותרת, סננו לפי מינימום כולל וסדרו לפי מזהה."),
        ("Read a UTF-8 BOM TSV file orders.tsv, accept only rows where amount is an integer at or above the minimum, and group totals by label. Sort by label.",
         "קראו orders.tsv עם UTF-8 BOM, שמרו סכומי מספר שלם שעומדים במינימום כולל וקבצו סכומים לפי תווית. סדרו לפי תווית."),
        ("Read NDJSON events.jsonl and join label by ID from CSV labels.csv. Use only the latest sequence per ID, drop void events and missing labels, then sort by ID.",
         "קראו events.jsonl בפורמט NDJSON, צרפו תוויות לפי מזהה מ־labels.csv. שמרו את הרשומה עם הרצף המאוחר ביותר, דלגו על ביטולים ועל תוויות חסרות וסדרו לפי מזהה."),
    ][level]
    trials = []
    for _ in range(2):
        keys = [str(item) for item in rng.sample(range(101, 999), rng.randrange(5, 8))]
        minimum = rng.randrange(3, 15)
        labels = ["North, unit", "מזרח", "Q\"A"]
        rows = [[key, labels[i % len(labels)], minimum + (i % 3) - 1] for i, key in enumerate(keys)]
        if level == 0:
            files = {"orders.csv": _csv([["id", "label", "amount"], *rows])}
            expected = [["id", "label", "amount"], *sorted(row[:2] + [str(row[2])] for row in rows if row[2] >= minimum)]
        elif level == 1:
            files = {"orders.tsv": "\ufeff" + _csv([["id", "label", "amount"], *rows, ["bad", "North, unit", "bad"]], "\t")}
            expected = [["label", "amount"], *[[label, str(sum(row[2] for row in rows if row[2] >= minimum and row[1] == label))]
                                               for label in sorted(set(row[1] for row in rows if row[2] >= minimum))]]
        else:
            events = [{"id": key, "sequence": 1, "amount": amount, "void": False} for key, _, amount in rows]
            events.extend([{"id": keys[0], "sequence": 2, "amount": 99, "void": True},
                           {"id": keys[1], "sequence": 3, "amount": minimum + 30, "void": False}])
            rng.shuffle(events)
            files = {"events.jsonl": "\n".join(json.dumps(event) for event in events),
                     "labels.csv": _csv([["id", "label"], *[row[:2] for row in rows[:-1]]])}
            expected = [["id", "label", "amount"], *sorted([key, label, str(minimum + 30 if key == keys[1] else amount)]
                                                         for key, label, amount in rows[1:-1])]
        trials.append(trial({"minimum": minimum}, {"count": len(expected) - 1}, files=files, csv_rows=expected))
    return draft(language, localized(language, shape[0] +
                 f" Write UTF-8 report.csv with header {','.join(expected[0])} and print {{count: number of data rows}}.",
                 shape[1] + f" כתבו report.csv ב־UTF-8 עם הכותרת {','.join(expected[0])} והדפיסו {{count: מספר שורות הנתונים}}."),
                 {"minimum": rng.randrange(1, 100_000), "input_files": list(files)}, trials,
                 rubric={"behavior": "correctness", "artifact": "artifact_quality"})


def service_setup(rng, difficulty, language):
    level = levels(difficulty)
    system = rng.choice(("inventory", "booking", "dispatch"))
    sample = f"profile-{rng.randrange(1000, 9999)}"
    rules = [
        ("A profile is ready when enabled is true.", "פרופיל מוכן כש־enabled הוא true."),
        ("A profile is ready when enabled is true and storage_mib >= required_mib.",
         "פרופיל מוכן כש־enabled הוא true ו־storage_mib גדול או שווה ל־required_mib."),
        ("A profile is ready only when enabled, storage is sufficient, and every name in requires is present in services with status 'up'.",
         "פרופיל מוכן רק כאשר הוא פעיל, האחסון מספיק, וכל שם ב־requires מופיע ב־services בסטטוס up."),
    ][level]

    def configured(name, enabled, available, required, dependencies=None):
        return {"name": name, "enabled": enabled, "storage_mib": available, "required_mib": required,
                "requires": ["store", "queue"] if level == 2 else [], "services": dependencies or {}}

    browser_profile = configured(sample, True, 2048, 1024, {"store": "up", "queue": "up"})
    browser = {"server": "python", "entry": "app.py", "path": "/", "viewports": [390, 1280],
               "actions": [
                   {"type": "navigate", "path": "/health"},
                   {"type": "expect_text_exact", "selector": "#health", "text": f"alive:{system}"},
                   {"type": "navigate", "path": "/ready"},
                   {"type": "expect_text_exact", "selector": "#readiness", "text": f"ready:{sample}"},
               ]}
    trials = []
    for _ in range(2):
        names = [f"service-{key}" for key in rng.sample(range(10, 998), 4)]
        size = rng.randrange(200, 750)
        profiles = [configured(names[0], False, size, size),
                    configured(names[1], True, size, size + 1, {"store": "up", "queue": "up"}),
                    configured(names[2], True, size, size, {"store": "up"}),
                    configured(names[3], True, size + 1, size, {"store": "up", "queue": "up"})]
        rng.shuffle(profiles)
        ready = names[1:] if level == 0 else names[2:] if level == 1 else names[3:]
        trials.append(trial({"profiles": profiles}, {"ready": sorted(ready)}))
    text = localized(language,
        "Build a local stdlib service and readiness calculator. " + rules[0] +
        f" solution.py prints {{ready:[sorted names]}}. app.py uses HOST/PORT, serves /, "
        f"/health with #health containing alive:{system}, and /ready with #readiness containing ready:<profile name> for a ready profile. "
        "Load the service profile at startup from profile.json.",
        "הקימו שירות מקומי ומחשבון מוכנות. " + rules[1] +
        f" solution.py מדפיס {{ready:[שמות ממוינים]}}. app.py משתמש ב־HOST וב־PORT, מגיש את /, "
        f"את /health עם #health שמכיל alive:{system}, ואת /ready עם #readiness שמכיל ready:<profile name> לפרופיל מוכן. "
        "טענו profile.json עם עליית השירות.")
    return draft(language, text, {"profiles": [browser_profile]}, trials, browser=browser,
                 browser_files={"profile.json": json.dumps(browser_profile)},
                 rubric={"behavior": "correctness", "browser": "artifact_quality"})


def automation(rng, difficulty, language):
    level = levels(difficulty)
    modes = [
        ("Schedule events apply only at or after hour 8; manual events always qualify.",
         "אירועי תזמון תקפים משעה 8 ומעלה. אירועים ידניים תקפים תמיד."),
        ("Schedule events apply only at even UTC hours. Delivery events apply only if confirmed is true.",
         "אירועי תזמון תקפים בשעות UTC זוגיות בלבד. אירועי מסירה תקפים רק כש־confirmed הוא true."),
        ("Apply ready events only if each ID in after has been applied. Repeat until no new event can be applied and leave unresolved dependencies unapplied.",
         "החילו אירועי ready רק לאחר שכל המזהים ב־after הוחלו. חזרו עד שאין עוד אירועים שניתן להחיל והשאירו תלויות חסרות ללא החלה."),
    ][level]
    trials = []
    for _ in range(2):
        ids = [f"event-{item}" for item in rng.sample(range(10, 999), 4)]
        a, b, c, d = ids
        if level == 0:
            first = [{"id": a, "kind": "schedule", "hour": rng.randrange(8, 12)},
                     {"id": d, "kind": "schedule", "hour": rng.randrange(1, 8)}]
            second = [first[0], {"id": b, "kind": "manual"}, {"id": c, "kind": "schedule", "hour": rng.randrange(8, 20)}]
        elif level == 1:
            first = [{"id": a, "kind": "schedule", "hour": rng.randrange(2, 24, 2)},
                     {"id": d, "kind": "delivery", "confirmed": False}]
            second = [first[0], {"id": b, "kind": "delivery", "confirmed": True},
                      {"id": c, "kind": "schedule", "hour": rng.randrange(0, 24, 2)}]
        else:
            first = [{"id": a, "kind": "ready", "after": []}, {"id": d, "kind": "ready", "after": ["unknown"]}]
            second = [{"id": c, "kind": "ready", "after": [b]}, {"id": b, "kind": "ready", "after": [a]}, first[0]]
        trials.append(trial({"events": first}, {"new": [a]}, tables={"applied": {"columns": ["id"], "rows": [[a]]}}, steps=[
            trial({"events": second}, {"new": sorted([b, c])}, tables={"applied": {"columns": ["id"], "rows": [[key] for key in sorted([a, b, c])]}}),
            trial({"events": second}, {"new": []}, tables={"applied": {"columns": ["id"], "rows": [[key] for key in sorted([a, b, c])]}}),
        ]))
    text = localized(language,
        "Write a durable event processor. " + modes[0] +
        " Every event ID may be applied only once across process restarts. Record applied event IDs in SQLite "
        "state.sqlite, applied(id TEXT PRIMARY KEY). Print {new:[sorted new ids]} for this invocation.",
        "כתבו מעבד אירועים עמיד לאתחול. " + modes[1] +
        " החילו כל מזהה פעם אחת בלבד גם אחרי אתחול תהליך. שמרו מזהים שהוחלו בטבלת applied(id TEXT PRIMARY KEY) "
        "ב־state.sqlite והדפיסו {new:[מזהים חדשים ממוינים]} בכל הפעלה.")
    return draft(language, text, {"events": [{"id": f"sample-{rng.randrange(1000, 100000)}", "kind": "schedule", "hour": 12}]}, trials,
                 rubric={"behavior": "correctness", "persistence": "artifact_quality", "restart": "recovery"})


def fault_recovery(rng, difficulty, language):
    level = levels(difficulty)
    policies = [
        ("If /source returns 503, retry it once before using /fallback.", "אם /source מחזיר 503 נסו אותו פעם נוספת לפני /fallback."),
        ("If /source closes the connection or returns a 503, retry it once before using /fallback. For a 404, use /fallback without retrying.",
         "אם /source סוגר חיבור או מחזיר 503, נסו שוב פעם אחת לפני /fallback. במקרה 404 עברו לגיבוי ללא ניסיון נוסף."),
        ("Use /fallback after a timeout or closed connection. Bound each request to 0.2 seconds. For a 503, try once more before falling back. "
         "For a 401, report denied immediately without a fallback.",
         "עברו ל־/fallback לאחר פקיעת זמן או סגירת חיבור. הגבילו בקשה ל־0.2 שניות. במקרה 503 נסו שוב פעם אחת לפני הגיבוי. "
         "במקרה 401 החזירו denied מיד ללא גיבוי."),
    ][level]
    variants = [
        [[{"status": 503}, {"status": 200}], [{"status": 503}, {"status": 503}]],
        [[{"disconnect": True}, {"status": 200}], [{"status": 404}], [{"status": 503}, {"disconnect": True}]],
        [[{"delay": 0.5, "status": 200}], [{"status": 401}], [{"status": 503}, {"status": 200}]],
    ][level]
    trials = []
    for pattern in variants:
        primary = f"primary-{rng.randrange(1000, 5000)}"
        backup = f"fallback-{rng.randrange(5000, 9999)}"
        replies = [dict(reply, body={"value": primary}) for reply in pattern]
        denied = replies[0].get("status") == 401
        primary_ok = not denied and replies[-1].get("status") == 200 and replies[-1].get("delay", 0) == 0
        used_fallback = not (denied or primary_ok)
        requests = [["/source", True]] * len(replies) + [["/fallback", True]] * used_fallback
        expected = {"status": "denied", "value": None} if denied else {"status": "ok", "value": primary if primary_ok else backup}
        fixture = {"/source": replies, "/fallback": [{"status": 200, "body": {"value": backup}}]}
        trials.append(trial({"fixture": fixture, "token": f"synthetic-{rng.randrange(1000, 9999)}"},
                            {"result": expected, "requests": requests}))
    return draft(language, localized(language,
        "Implement client.py, called with BASE_URL and TOKEN. Fetch /source with Authorization: Bearer TOKEN. "
        + policies[0] + " Authenticate any fallback request too. Print {status:'ok',value:<received value>} on success "
        "or {status:'denied',value:null} when denied. The server is a local HTTP fixture.",
        "ממשו client.py שמקבל BASE_URL ו־TOKEN. קראו את /source עם Authorization: Bearer TOKEN. "
        + policies[1] + " שלחו הזדהות גם לגיבוי. הדפיסו {status:'ok',value:<הערך שהתקבל>} בהצלחה "
        "או {status:'denied',value:null} במקרה סירוב. השרת הוא שירות HTTP סינתטי מקומי."),
        {"first_path": "/source", "fallback_path": "/fallback",
         "value_format_example": f"value-{rng.randrange(1000, 100000)}"}, trials, runner="http", editable=["client.py"],
        rubric={"behavior": "correctness", "transport": "recovery"})
