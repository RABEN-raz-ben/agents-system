"""Generated decision tasks with integer arithmetic and finite search oracles."""

from itertools import product

from .contract import Draft, Family


def translated(language, english, hebrew):
    return hebrew if language == "he" else english


def level(difficulty):
    return {"easy": 0, "medium": 1, "hard": 2}[difficulty]


def identifiers(rng, prefix, count):
    return [f"{prefix}{value}" for value in sorted(rng.sample(range(100, 1000), count))]


def profitability(rng, difficulty, language):
    tier = level(difficulty)
    offers = []
    for offer_id in identifiers(rng, "offer-", 3 + tier):
        unit_cost = rng.randint(6, 23)
        offers.append({"id": offer_id, "cost_per_unit": unit_cost, "price_per_unit": unit_cost + rng.randint(-5, 25),
                       "units_per_lot": rng.randint(2, 7), "max_lots": rng.randint(1, 3),
                       "setup_cost": rng.randint(3, 18), "hours_per_lot": rng.randint(1, 6)})
    constraints = {"cash": rng.randint(65, 130) + 45 * tier, "hours": rng.randint(5, 11) + 4 * tier,
                   "max_offers": tier + 1, "reserve": rng.randint(15, 40) if tier == 2 else 0}
    best_rank = None
    for quantities in product(*(range(offer["max_lots"] + 1) for offer in offers)):
        chosen = [(offer, quantity) for offer, quantity in zip(offers, quantities) if quantity]
        hours = sum(offer["hours_per_lot"] * quantity for offer, quantity in chosen)
        cash = sum(offer["setup_cost"] + offer["cost_per_unit"] * offer["units_per_lot"] * quantity
                   for offer, quantity in chosen)
        if (len(chosen) > constraints["max_offers"] or hours > constraints["hours"]
                or cash > constraints["cash"] - constraints["reserve"]):
            continue
        profit = sum(offer["price_per_unit"] * offer["units_per_lot"] * quantity for offer, quantity in chosen) - cash
        rank = (-profit, cash, quantities)
        if best_rank is None or rank < best_rank:
            best_rank = rank
            best_hours = hours
    profit, cash, quantities = best_rank
    prompt = translated(language,
        "Choose whole lots to maximize profit (sales minus purchase and setup). Pay setup once per selected offer. "
        "Keep the cash reserve untouched, respect all limits and allow buying nothing. Break ties by least cash "
        "spent, then lexicographically smallest lot-count vector ordered by offer ID. Return lots (all offer IDs, "
        "including zero), profit, cash_spent and hours as integers.",
        "בחרו כמות אצוות שלמות למקסום הרווח (מכירות פחות רכש והקמה). דמי הקמה משולמים פעם אחת לכל הצעה שנבחרה. "
        "שמרו על עתודת המזומן וכבדו את המגבלות. אפשר לא לקנות כלום. בשוויון העדיפו הוצאה נמוכה יותר ואז את וקטור "
        "הכמויות הקטן לקסיקוגרפית לפי מזהי ההצעות. החזירו lots עם כל מזהי ההצעות כולל אפסים, ו־profit, cash_spent ו־hours כמספרים שלמים.")
    return Draft(prompt, {"offers": offers, "constraints": constraints},
                 {"lots": dict(zip((offer["id"] for offer in offers), quantities)), "profit": -profit,
                  "cash_spent": cash, "hours": best_hours})


def document_history(rng, difficulty, language):
    tier = level(difficulty)
    fields = ("capacity", "renewal_days", "fee")[:2 + (tier > 0)]
    cutoff = rng.randint(5, 8)
    record_ids = identifiers(rng, "record-", 5 + tier)
    records = [{"id": record_ids[0], "day": 1, "status": "approved", "region": "target",
                "fields": {field: rng.randint(12, 90) for field in fields}}]
    patterns = [(2, "approved", "target"), (cutoff + 1, "approved", "target"),
                (cutoff - 1, "draft", "target"), (cutoff, "approved", "other"),
                (cutoff, "approved", "target"), (3, "withdrawn", "target")]
    for record_id, (day, status, region) in zip(record_ids[1:], patterns):
        changed = rng.sample(fields, 1 if tier == 0 else rng.randint(1, len(fields)))
        records.append({"id": record_id, "day": day, "status": status, "region": region,
                        "fields": {field: rng.randint(100, 400) for field in changed}})
    values = {}
    evidence = {}
    for record in sorted(records, key=lambda item: item["day"]):
        if record["day"] <= cutoff and record["status"] == "approved" and record["region"] == "target":
            values.update(record["fields"])
            evidence.update(dict.fromkeys(record["fields"], record["id"]))
    rng.shuffle(records)
    prompt = translated(language,
        "Reconcile the documents for region target as of cutoff_day, inclusive. Only approved records apply. "
        "Each correction replaces only the fields it explicitly mentions. Return values (effective value per field) "
        "and evidence (the exact controlling record ID per field).",
        "יש ליישב את המסמכים לגבי אזור target נכון ל־cutoff_day כולל. רק מסמכים מאושרים חלים. תיקון מחליף רק שדות "
        "שצוינו בו במפורש. החזירו values עם הערך העדכני לכל שדה ו־evidence עם מזהה המסמך הקובע לכל שדה.")
    return Draft(prompt, {"records": records, "cutoff_day": cutoff}, {"values": values, "evidence": evidence},
                 {"evidence": "grounding"})


def _schedule_score(assignments, tasks, workers, budget):
    assigned = [(task, worker) for task, worker in zip(tasks, assignments) if worker]
    finished = {task["id"]: task["start"] + task["duration"] for task, _ in assigned}
    worker_hours = dict.fromkeys(workers, 0)
    worker_slots = {worker: set() for worker in workers}
    cost, value = 0, 0
    for task, worker_id in assigned:
        worker = workers[worker_id]
        if any(finished.get(required, task["start"] + 1) > task["start"] for required in task["prerequisites"]):
            return None
        slots = set(range(task["start"], task["start"] + task["duration"]))
        worker_hours[worker_id] += task["duration"]
        if (task["skill"] not in worker["skills"] or slots & worker_slots[worker_id]
                or worker_hours[worker_id] > worker["max_hours"]):
            return None
        worker_slots[worker_id].update(slots)
        cost += task["duration"] * worker["hourly_cost"]
        value += task["value"]
    return (-value, cost, assignments) if cost <= budget else None


def scheduling(rng, difficulty, language):
    tier = level(difficulty)
    skills = ["design", "operations", "quality"][:2 + (tier > 0)]
    workers = {worker_id: {"skills": [skill, *[other for other in skills if other != skill and rng.random() < .3]],
                           "max_hours": rng.randint(2, 5), "hourly_cost": rng.randint(3, 9)}
               for worker_id, skill in zip(identifiers(rng, "worker-", len(skills)), skills)}
    tasks = []
    for task_id in identifiers(rng, "job-", 4 + tier):
        start = rng.randint(0, 4 + tier)
        duration = rng.randint(1, 2)
        prior = [task["id"] for task in tasks if task["start"] + task["duration"] <= start]
        prereqs = sorted(rng.sample(prior, rng.randint(0, min(len(prior), tier + 1))))
        tasks.append({"id": task_id, "skill": rng.choice(skills), "start": start, "duration": duration,
                      "prerequisites": prereqs, "value": rng.randint(8, 90)})
    budget = rng.randint(12, 25) + tier * 8
    possibilities = product(["", *workers], repeat=len(tasks))
    negative_value, cost, assignment = min(score for vector in possibilities
                                           if (score := _schedule_score(vector, tasks, workers, budget)) is not None)
    prompt = translated(language,
        "Assign each job to one worker or skip it. Jobs have fixed [start, start+duration) slots. Each prerequisite "
        "must be assigned and finish by the job's start. Enforce qualifications, nonoverlap, each worker's hour cap "
        "and the total budget. Maximize value, then minimize cost, then choose the lexicographically smallest worker "
        "ID vector by ascending job ID with skipped jobs sorting first. Return assignment (all job IDs with worker "
        "IDs or null), value and cost (integers).",
        "הקצו כל עבודה לעובד אחד או ותרו עליה. לעבודה טווח קבוע של שעות כולל שעת ההתחלה ולא כולל שעת הסיום. "
        "כל תנאי מקדים חייב להיות משובץ ולהסתיים עד תחילת העבודה. אכפו כישורים, היעדר חפיפה, מגבלת שעות לעובד "
        "ותקציב. מקסמו ערך, אחר כך צמצמו עלות, ואז בחרו את וקטור מזהי העובדים הקטן לקסיקוגרפית לפי מזהה עבודה "
        "עולה כאשר עבודה שלא שובצה ממוינת ראשונה. החזירו assignment עבור כל עבודה עם מזהה עובד או null, ו־value ו־cost כמספרים שלמים.")
    return Draft(prompt, {"jobs": tasks, "workers": workers, "budget": budget},
                 {"assignment": {task["id"]: worker or None for task, worker in zip(tasks, assignment)},
                  "value": -negative_value, "cost": cost})


def _probabilities(rng, size):
    cutoffs = [0, *sorted(rng.sample(range(1, 100), size - 1)), 100]
    return [end - start for start, end in zip(cutoffs, cutoffs[1:])]


def risk_tradeoff(rng, difficulty, language):
    tier = level(difficulty)
    states = 2 + (tier > 0)
    distributions = {"nominal": _probabilities(rng, states)}
    if tier == 2:
        distributions["stress"] = _probabilities(rng, states)
    overhead = rng.choice([0, 0, 0, rng.randint(28, 65)])
    alternatives = {name: {"cost": rng.randint(8, 35) + overhead,
                           "state_revenues": [rng.randint(0, 90) for _ in range(states)]}
                    for name in identifiers(rng, "option-", 3 + tier)}
    alternatives["skip"] = {"cost": 0, "state_revenues": [0] * states}
    loss_limit = rng.randint(8, 40)
    ranking = []
    for name, option in alternatives.items():
        net = [revenue - option["cost"] for revenue in option["state_revenues"]]
        if min(net) >= -loss_limit:
            expected_x100 = min(sum(amount * percentage for amount, percentage in zip(net, percent))
                                for percent in distributions.values())
            ranking.append((-expected_x100, -min(net), name))
    expected_x100, worst_net, choice = min(ranking)
    prompt = translated(language,
        "Choose the alternative with the greatest worst expected net across the listed probability distributions. "
        "Deduct the cost in every state. Reject options with any state net below minus loss_limit. On ties prefer "
        "higher worst single-state net, then smallest ID. State order is consistent in all arrays. Return choice, "
        "expected_net_x100 (expected net multiplied by 100, exactly) and worst_state_net.",
        "בחרו בחלופה בעלת תוחלת הנטו הגרועה הגבוהה ביותר מבין כל התפלגויות ההסתברות הנתונות. הפחיתו עלות בכל מצב. "
        "פסלו חלופות שבהן הנטו במצב כלשהו קטן מהערך השלילי של loss_limit. בשוויון העדיפו נטו מינימלי גבוה יותר "
        "במצב בודד ואז מזהה קטן יותר. סדר המצבים זהה בכל המערכים. החזירו choice, expected_net_x100 (תוחלת הנטו כפול 100 במדויק) ו־worst_state_net.")
    return Draft(prompt, {"options": alternatives, "probability_percent": distributions, "loss_limit": loss_limit},
                 {"choice": choice, "expected_net_x100": -expected_x100, "worst_state_net": -worst_net})


def incomplete_decision(rng, difficulty, language):
    tier = level(difficulty)
    ceiling = rng.randint(55, 140)
    hours = rng.randint(4, 9)
    rules = {"price": {"max": ceiling}, "response_hours": {"max": hours}, "audit": {"equals": True}}
    if tier > 0:
        rules["support_months"] = {"min": rng.randint(6, 24)}
    if tier == 2:
        rules["residency"] = {"equals": rng.choice(["zone-a", "zone-b", "zone-c"])}
    candidates = {}
    comparison = {}
    for candidate in identifiers(rng, "vendor-", 2 + tier):
        records = {}
        adverse = []
        missing = []
        for field, rule in rules.items():
            operation, threshold = next(iter(rule.items()))
            if operation == "equals":
                good = threshold
                bad = False if field == "audit" else "unapproved-zone"
            else:
                delta = rng.randint(1, 4)
                good = threshold - delta if operation == "max" else threshold + delta
                bad = threshold + delta if operation == "max" else threshold - delta
            records[field] = rng.choice([good, None, bad, good, good])
            if records[field] is None:
                missing.append(field)
            elif records[field] != good:
                adverse.append(field)
        candidates[candidate] = records
        comparison[candidate] = {"failed": sorted(adverse), "unknown": sorted(missing)}
    approved = [name for name, result in comparison.items() if not result["failed"] and not result["unknown"]]
    choice = min(approved, key=lambda name: (candidates[name]["price"], name), default=None)
    decision = "select" if choice else "needs_info" if any(not result["failed"] for result in comparison.values()) else "reject"
    prompt = translated(language,
        "Apply every mandatory rule. Null is unverified, never a failure or a pass. If fully verified candidates "
        "exist, select the cheapest then smallest ID. If none exist, needs_info if any candidate has no known "
        "failure, otherwise reject. Return decision (select, needs_info or reject), choice (ID or null), and "
        "assessment (object keyed by candidate ID with failed and unknown arrays of field names, sorted).",
        "החילו את כל הדרישות המחייבות. null מסמן מידע שטרם אומת ואינו נחשב הצלחה או כשל. אם יש ספקים מאומתים "
        "לחלוטין, בחרו את הזול ביותר ובשוויון את המזהה הקטן ביותר. אחרת החזירו needs_info אם יש ספק ללא כשל ידוע, "
        "או reject אם כולם נכשלו בדרישה ידועה. החזירו decision, choice (מזהה או null), ו־assessment עם מערכי failed "
        "ו־unknown של שמות שדות ממוינים לכל מזהה ספק.")
    return Draft(prompt, {"requirements": rules, "vendor_records": candidates},
                 {"decision": decision, "choice": choice, "assessment": comparison},
                 {"assessment": "completeness"})


FAMILIES = (
    Family(1, "profitability", "reasoning", profitability, components=("orchestration/", "models/")),
    Family(2, "document-history", "reasoning", document_history, components=("memory/", "frontend/")),
    Family(3, "work-scheduling", "reasoning", scheduling, components=("orchestration/", "automation/")),
    Family(4, "business-risk", "reasoning", risk_tradeoff, components=("orchestration/", "models/")),
    Family(5, "incomplete-decision", "reasoning", incomplete_decision, components=("orchestration/", "models/")),
)
