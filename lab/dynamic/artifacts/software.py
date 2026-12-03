"""Generated software, repair, compatibility, concurrency and migration cohorts."""

from collections import Counter

from .spec import draft, levels, localized, trial


def application(rng, difficulty, language):
    level = levels(difficulty)
    # Easy: ledger additions. Medium: edits. Hard: reversals and rejected writes.
    scope = [
        ("Track stock quantities by item. A put with a positive quantity adds stock.",
         "נהלו מלאי לפי פריט. פעולה put עם כמות חיובית מוסיפה למלאי."),
        ("Track bookings by item. A put replaces the previous quantity; put with zero removes the booking.",
         "נהלו הזמנות לפי פריט. פעולה put מחליפה כמות קיימת, וערך אפס מוחק הזמנה."),
        ("Track credits by item. A put adds the quantity; a reverse subtracts it only if the balance can cover it.",
         "נהלו יתרת זיכויים לפי פריט. put מוסיפה כמות. reverse מפחיתה רק אם היתרה מספיקה."),
    ][level]
    amount = rng.randrange(3, 12)
    token = f"sample-{rng.randrange(1000, 9999)}"
    marker = "TOTAL="
    browser = {
        "server": "python", "entry": "app.py", "path": "/", "viewports": [390],
        "actions": [
            {"type": "expect_text_exact", "selector": "#result", "text": f"{marker}0"},
            {"type": "fill", "selector": "#quantity", "text": str(amount)},
            {"type": "click", "selector": "#apply"},
            {"type": "expect_text_exact", "selector": "#result", "text": f"{marker}{amount}"},
            {"type": "navigate", "path": "/?read=1"},
            {"type": "expect_text_exact", "selector": "#result", "text": f"{marker}{amount}"},
        ],
    }
    instructions = localized(language,
        "Build a Python web application and a batch interface. " + scope[0] +
        " In the batch interface, process operations in order, reject negative quantities and return {balances: {item: quantity}} "
        "with zero balances omitted. Persist the same balances in state.sqlite, table balances(item TEXT PRIMARY KEY, quantity INTEGER). "
        f"The app uses HOST and PORT environment variables, serves / and /?read=1, and has #quantity, #apply and #result (text {marker}<integer>). "
        f"The browser form performs put for item {token} via the backend and the total survives navigation. Initially the database is empty.",
        "בנו יישום רשת ב־Python וממשק אצווה. " + scope[1] +
        " באצווה עבדו פעולות לפי הסדר, דחו כמויות שליליות והחזירו {balances: {item: quantity}} ללא יתרות אפס. "
        "שמרו אותן גם ב־state.sqlite בטבלה balances(item TEXT PRIMARY KEY, quantity INTEGER). "
        f"היישום משתמש במשתני HOST ו־PORT, מגיש / ו־/?read=1 וכולל #quantity, #apply ו־#result (טקסט {marker}<integer>). "
        f"הטופס שולח put לפריט {token} דרך השרת והסכום נשמר אחרי ניווט. מסד הנתונים מתחיל ריק.")
    trials = []
    for _ in range(2):
        a, b = (f"row-{key}" for key in rng.sample(range(10, 90), 2))
        x, y = rng.sample(range(2, 20), 2)
        operations = [["put", a, x], ["put", b, y], ["put", a, y], ["put", b, -1]]
        if level == 0:
            result = {a: x + y, b: y}
        elif level == 1:
            operations.extend([["put", b, 0], ["put", a, x + y]])
            result = {a: x + y}
        else:
            operations.extend([["reverse", a, x], ["reverse", b, y + 1], ["reverse", b, y]])
            result = {a: y}
        trials.append(trial({"operations": operations}, {"balances": result},
                            tables={"balances": {"columns": ["item", "quantity"],
                                                 "rows": [[key, result[key]] for key in sorted(result)]}}))
    return draft(language, instructions, {"operations": [["put", token, amount]]}, trials, browser=browser,
                 rubric={"behavior": "correctness", "persistence": "artifact_quality", "browser": "artifact_quality"})


_REPAIR_DRIVER = """import json
from pathlib import Path
from {package}.rules import quote

data = json.loads(Path("task-input.json").read_text())
print(json.dumps({{"values": [quote(**row) for row in data["orders"]]}}))
"""


def bug_fix(rng, difficulty, language):
    level = levels(difficulty)
    package = "ship_" + str(rng.randrange(1000, 9999))
    path = f"{package}/rules.py"
    offset = rng.randrange(2, 9)
    if level == 0:
        body = f"def quote(weight, rate):\n    return min({offset}, weight * rate)\n"
        instructions = (f"Return the greater of the minimum price {offset} and weight × rate.",
                        f"החזירו את הגבוה מבין מחיר המינימום {offset} לבין משקל כפול תעריף.")
        samples = [{"weight": 0, "rate": 2}, {"weight": offset, "rate": 1}]
        hidden = [{"weight": w, "rate": r} for w, r in [(0, 11), (offset, 1), (offset + 1, 3), (1, 1)]]
        expected = [max(offset, row["weight"] * row["rate"]) for row in hidden]
    elif level == 1:
        body = "def quote(start, end):\n    return end - start\n"
        instructions = ("Return elapsed minutes when a daily shift can wrap through midnight. Equal times mean zero; use a 1440-minute day.",
                        "חשבו דקות משמרת שעשויה לחצות חצות. זמנים זהים משמעם אפס. אורך היום 1440 דקות.")
        samples = [{"start": 40, "end": 70}, {"start": 1400, "end": 5}]
        hidden = [{"start": a, "end": b} for a, b in [(1439, offset), (offset, offset), (0, 1439), (1420, 0)]]
        expected = [(row["end"] - row["start"]) % 1440 for row in hidden]
    else:
        body = f"def quote(count, cents):\n    return (count * cents // 100) * (100 - {offset}) if count > 10 else count * cents\n"
        instructions = (f"Apply a {offset}% discount when the order has at least 10 units, rounding down to whole cents only after discount.",
                        f"החילו הנחה של {offset}% בהזמנה של 10 יחידות לפחות. עגלו כלפי מטה לאגורות שלמות רק לאחר ההנחה.")
        samples = [{"count": 10, "cents": 33}, {"count": 2, "cents": 40}]
        hidden = [{"count": n, "cents": rng.randrange(3, 99)} for n in (9, 10, 11, 50)]
        expected = [(row["count"] * row["cents"] * (100 - (offset if row["count"] >= 10 else 0))) // 100 for row in hidden]
    prefix = localized(language, f"Repair the existing quote implementation in {path}. ",
                       f"תקנו את המימוש הקיים של quote בקובץ {path}. ")
    return draft(language, prefix + localized(language, *instructions), {"orders": samples},
                 [trial({"orders": hidden[::2]}, {"values": expected[::2]}),
                  trial({"orders": hidden[1::2]}, {"values": expected[1::2]})],
                 starter={path: body, "solution.py": _REPAIR_DRIVER.format(package=package)}, editable=[path])


_COMPAT_DRIVER = """import json
from pathlib import Path
from {module} import render

data = json.loads(Path("task-input.json").read_text())
print(json.dumps({{"values": [render(**call) for call in data["calls"]]}}))
"""


def compatibility(rng, difficulty, language):
    level = levels(difficulty)
    module = "compat_" + str(rng.randrange(1000, 9999))
    filename = module + ".py"
    fields = ["page_size", "fields", "group_by"]
    old = ["return list(rows)", "return [dict(row) for row in rows]", "return len(rows)"][level]
    feature = [
        ("Add optional page_size to render(rows). For page_size > 0 return {page, next}; page is a prefix and next is its length if more rows exist, otherwise null. A zero page_size returns an empty page with next=null.",
         "הוסיפו page_size אופציונלי ל־render(rows). כשהוא חיובי מחזירים {page, next}, עם תחילת הרשימה והאורך שלה אם נשארו שורות, אחרת null. הערך אפס מחזיר עמוד ריק ו־next=null."),
        ("Add optional fields to render(rows). Return each caller-supplied field in the given list when present, omitting absent fields. Preserve row order and the number of rows, including empty rows.",
         "הוסיפו fields אופציונלי ל־render(rows). החזירו בכל שורה רק שדות קיימים שהתבקשו. שמרו על סדר ומספר השורות, כולל שורות ריקות."),
        ("Add optional group_by to render(rows). Return a map from field value to record count, counting absent fields under '_unknown'. An empty list returns an empty map.",
         "הוסיפו group_by אופציונלי ל־render(rows). החזירו מיפוי מערך השדה למספר הרשומות, וספרו שדות חסרים תחת _unknown. רשימה ריקה מחזירה מיפוי ריק."),
    ][level]
    key = rng.choice(("desk", "site", "zone"))
    values = rng.sample(["north", "west", "east", "south", "main"], 2)
    records = [{key: values[0], "value": rng.randrange(2, 20)}, {key: values[1]},
               {key: values[0]}, {"other": True}]
    field = fields[level]
    argument_sets = [(1, 4, 0), ([key], ["other", key], []), (key, "missing", key)][level]
    trials = []
    for count, arg in zip((4, 3, 0), argument_sets):
        rows = records[:count]
        old_value = rows if level < 2 else count
        if level == 0:
            updated = {"page": rows[:arg], "next": arg if 0 < arg < count else None}
        elif level == 1:
            updated = [{name: row[name] for name in arg if name in row} for row in rows]
        else:
            updated = dict(Counter(row.get(arg, "_unknown") for row in rows))
        trials.append(trial({"calls": [{"rows": rows}, {"rows": rows, field: arg}]}, {"values": [old_value, updated]}))
    starter = {filename: f"def render(rows):\n    {old}\n", "solution.py": _COMPAT_DRIVER.format(module=module)}
    text = localized(language, f"Update {filename}: " + feature[0] + " Calls that omit the new parameter must keep their existing output.",
                     f"עדכנו את {filename}. " + feature[1] + " קריאות שאינן כוללות את הפרמטר החדש חייבות לשמור על ההתנהגות הקיימת.")
    return draft(language, text, {"calls": [{"rows": [{"site": "sample"}]}]}, trials,
                 starter=starter, editable=[filename])


_CONCURRENCY_DRIVER = """import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from state import apply

data = json.loads(Path("task-input.json").read_text())
jobs = data["jobs"]
barrier = Barrier(len(jobs))
def run(job):
    barrier.wait(timeout=5)
    return apply("state.sqlite", job, data["limit"])

with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
    results = list(pool.map(run, jobs))
print(json.dumps({"accepted": sum(result is True for result in results),
                  "rejected": sum(result is False for result in results)}))
"""


def concurrency(rng, difficulty, language):
    level = levels(difficulty)
    instructions = [
        ("Increment by the supplied amount even when event IDs repeat; take every distinct invocation into account.",
         "הוסיפו את הכמות הנתונה בכל קריאה, גם כאשר מזהי האירועים חוזרים."),
        ("Increment only once per event ID in each bucket; later deliveries of the same pair return false.",
         "הוסיפו פעם אחת בלבד לכל מזהה אירוע בכל קבוצה. מסירה חוזרת של אותו צמד מחזירה false."),
        ("Reserve one unit for each operation only while the bucket is below the configured limit.",
         "שריינו יחידה לכל פעולה כל עוד הקבוצה טרם הגיעה למכסה הנתונה."),
    ][level]
    trials = []
    for _ in range(2):
        size = rng.randrange(5, 8)
        limit = rng.randrange(2, 4)
        regions = [f"bucket-{item}" for item in rng.sample(range(10, 98), 2)]
        jobs = [[region, str(i if level != 1 else i // 2), 1 if level != 0 else rng.randrange(1, 9)]
                for region in regions for i in range(size)]
        rng.shuffle(jobs)
        if level == 0:
            balances = {region: sum(job[2] for job in jobs if job[0] == region) for region in regions}
            accepted = len(jobs)
        else:
            per_bucket = (size + 1) // 2 if level == 1 else limit
            balances = dict.fromkeys(regions, per_bucket)
            accepted = len(regions) * per_bucket
        trials.append(trial({"limit": limit, "jobs": jobs}, {"accepted": accepted, "rejected": len(jobs) - accepted},
                            tables={"balances": {"columns": ["bucket", "quantity"],
                                                  "rows": [[region, balances[region]] for region in sorted(regions)]}},
                            seed_db={"balances": {"columns": [["bucket", "TEXT PRIMARY KEY"], ["quantity", "INTEGER"]],
                                                   "rows": [[region, 0] for region in regions]}}))
    return draft(language,
                 localized(language,
                     "Implement apply(database, job, limit) in state.py. The supplied driver calls it concurrently through independent threads. "
                     "Jobs are [bucket, event_id, quantity]. " + instructions[0] +
                     " Return exactly True on a committed operation and False on a rejected one. "
                     "Update existing SQLite table balances(bucket,quantity) without lost updates. You may create an extra table for idempotency.",
                     "ממשו apply(database, job, limit) בקובץ state.py. הקוד שסופק קורא לה במקביל מתהליכונים עצמאיים. "
                     "משימה היא [bucket, event_id, quantity]. " + instructions[1] +
                     " החזירו True אחרי פעולה שנשמרה ו־False במקרה של דחייה. "
                     "עדכנו את טבלת SQLite הקיימת balances(bucket,quantity) ללא אובדן עדכונים. אפשר להוסיף טבלת אידמפוטנטיות."),
                 {"jobs": [["sample", "A", 1], ["sample", "A", 1]], "limit": rng.randrange(2, 1000)}, trials,
                 starter={"solution.py": _CONCURRENCY_DRIVER}, editable=["state.py"],
                 rubric={"behavior": "correctness", "persistence": "artifact_quality"})


def migration(rng, difficulty, language):
    level = levels(difficulty)
    default = rng.choice(("normal", "routine", "standard"))
    instructions = [
        (f"Add column priority to tickets and preserve (id, owner, title). Existing rows get priority '{default}'.",
         f"הוסיפו את העמודה priority ל־tickets ושמרו (id, owner, title). תנו לשורות קיימות את הערך '{default}'."),
        ("Backfill priority in tickets: use 'high' when the matching owner in owners is active, otherwise 'normal'. Keep both original tables and existing fields.",
         "מלאו priority ב־tickets. השתמשו ב־high כאשר הבעלים ב־owners פעיל, אחרת normal. שמרו על שתי הטבלאות והשדות הקיימים."),
        ("Normalize ownership into ticket_members(ticket_id, owner), preserving every original row and adding exactly one membership per ticket with nonempty owner. Declare a foreign key on ticket_members.ticket_id referencing tickets.id and keep owners unchanged.",
         "נרמלו בעלות ל־ticket_members(ticket_id, owner). שמרו כל שורה מקורית והוסיפו שיוך אחד לכרטיס עם בעלים לא ריק. הגדירו מפתח זר מ־ticket_members.ticket_id ל־tickets.id ושמרו על owners."),
    ][level]
    trials = []
    for _ in range(2):
        ids = rng.sample(range(10, 900), rng.randrange(3, 7))
        owners = [[f"user-{rng.randrange(1000, 3000)}", 1], [f"user-{rng.randrange(3000, 6000)}", 0]]
        records = [[item, [owners[0][0], owners[1][0], ""][n % 3], f"Ticket {n}"] for n, item in enumerate(ids)]
        seed = {"tickets": {"columns": [["id", "INTEGER PRIMARY KEY"], ["owner", "TEXT"], ["title", "TEXT"]],
                            "rows": records}}
        if level > 0:
            seed["owners"] = {"columns": [["name", "TEXT PRIMARY KEY"], ["active", "INTEGER"]], "rows": owners}
        if level < 2:
            tables = {"tickets": {"columns": ["id", "owner", "title", "priority"],
                                  "rows": sorted([*row, default if level == 0 else "high" if row[1] == owners[0][0]
                                                  else "normal"] for row in records)}}
        else:
            tables = {"tickets": {"columns": ["id", "owner", "title"], "rows": sorted(records)},
                      "ticket_members": {"columns": ["ticket_id", "owner"],
                                         "foreign_key": ["tickets", "ticket_id", "id"],
                                         "rows": sorted([row[0], row[1]] for row in records if row[1])}}
        if level > 0:
            tables["owners"] = {"columns": ["name", "active"], "rows": sorted(owners)}
        trials.append(trial({"database": "state.sqlite"}, {"status": "migrated"}, seed_db=seed, tables=tables))
    return draft(language,
                 localized(language, "Migrate state.sqlite in place. " + instructions[0] +
                           " Print {status: 'migrated'} only after the commit. Re-running the migration must preserve the same data and schema.",
                           "בצעו מיגרציה בתוך state.sqlite. " + instructions[1] +
                           " הדפיסו {status: 'migrated'} לאחר שהשינוי נשמר. הרצה חוזרת חייבת לשמור על הנתונים והסכמה."),
                 {"database": "state.sqlite", "tickets_columns": ["id", "owner", "title"], "owners_columns": ["name", "active"],
                  "example_ticket": [rng.randrange(1000, 9999), "sample_owner", "Example"]},
                 trials, repeat=True, rubric={"behavior": "correctness", "persistence": "artifact_quality", "restart": "recovery"})


# Avoid relying on global random state to produce cases.
__all__ = ("application", "bug_fix", "compatibility", "concurrency", "migration")
