"""Controlled research tasks from dated, synthetic primary source records.

The candidate receives records and rules. The evaluator checks claim-specific evidence,
including whether each cited record is current, relevant, and supports that claim.
"""

from .contract import Draft, Family
from .reasoning import identifiers, level, translated


def product_availability(rng, difficulty, language):
    tier = level(difficulty)
    as_of = rng.randint(10, 17)
    items = identifiers(rng, "item-", 4 + tier)
    budget = rng.randint(8500, 17000)
    latest_delivery = as_of + rng.randint(3, 8)
    minimum_warranty = rng.choice([6, 12, 18]) if tier > 0 else 0
    required_features = rng.sample(["quiet", "portable", "rechargeable"], tier + 1)
    listings, inventory, promotions, matching = [], [], [], []
    featured_item = rng.choice(items) if rng.random() < (0.24 if tier == 0 else 0.48) else None
    for index, item in enumerate(items):
        features = rng.sample(["quiet", "portable", "rechargeable"], rng.randint(1, 3))
        listings.append({"source": f"catalog-{index}", "item": item, "features": features,
                         "warranty_months": rng.choice([0, 6, 12, 24]), "price_cents": rng.randint(5800, 18000),
                         "shipping_cents": rng.randint(0, 2000)})
        index_stock = [{"source": f"inventory-{index}-{update}", "item": item, "day": day,
                        "quantity": rng.choice([0, 1, 5]), "delivery_day": as_of + rng.randint(2, 9)}
                       for update, day in enumerate((as_of - 5, as_of - rng.randint(0, 4), as_of + 1))]
        inventory.extend(index_stock)
        if tier == 2:
            start_day = as_of - rng.randint(-2, 6)
            promotions.append({"source": f"promotion-{index}", "item": item, "discount_cents": rng.randint(800, 3200),
                               "from_day": start_day, "until_day": start_day + rng.randint(1, 7)})
        if item == featured_item:
            candidate_cost = budget - rng.randint(200, 1500)
            if tier == 2:
                promotion = promotions[-1]
                promotion.update(from_day=as_of - 1, until_day=as_of + 3, discount_cents=rng.randint(1600, 3200))
                candidate_cost += promotion["discount_cents"]
            listing = listings[-1]
            listing.update(features=sorted(set(features) | set(required_features)),
                           warranty_months=max(minimum_warranty, listing["warranty_months"]),
                           price_cents=candidate_cost - listing["shipping_cents"])
            index_stock[1].update(quantity=rng.randint(1, 5), delivery_day=rng.randint(as_of + 1, latest_delivery))
    for listing in listings:
        item = listing["item"]
        stock = max((entry for entry in inventory if entry["item"] == item and entry["day"] <= as_of),
                    key=lambda entry: entry["day"])
        promotion = next((entry for entry in promotions if entry["item"] == item
                          and entry["from_day"] <= as_of <= entry["until_day"]), None)
        cost = listing["price_cents"] + listing["shipping_cents"] - (promotion["discount_cents"] if promotion else 0)
        if (cost <= budget and stock["quantity"] > 0 and stock["delivery_day"] <= latest_delivery
                and listing["warranty_months"] >= minimum_warranty and set(required_features) <= set(listing["features"])):
            matching.append((cost, item, {"catalog": listing["source"], "inventory": stock["source"],
                                           "promotion": promotion["source"] if promotion else None}))
    best = min(matching, default=None)
    rng.shuffle(inventory)
    rng.shuffle(listings)
    prompt = translated(language,
        "Find the cheapest eligible product in these synthetic seller records. Product must have every requested feature, "
        "meet minimum warranty, show positive stock in the newest inventory record on or before as_of_day, and arrive "
        "by latest_delivery_day. Include shipping and subtract any per-item discount active that day (inclusive) before "
        "applying the budget. On price ties use smallest item ID. Return item and total_cents, plus evidence containing "
        "catalog, inventory and promotion source IDs (promotion may be null). If no product qualifies, all three top-level fields are null.",
        "מצאו את המוצר הכשיר הזול ביותר ברשומות הספקים הסינתטיות. נדרשים כל המאפיינים, אחריות מינימלית, מלאי חיובי "
        "ברשומת המלאי החדשה ביותר עד as_of_day כולל, והגעה עד latest_delivery_day. הוסיפו דמי משלוח והפחיתו הנחה "
        "תקפה ביום הבדיקה, כולל היום הראשון והאחרון, לפני השוואה לתקציב. בשוויון בחרו את המזהה הקטן ביותר. החזירו "
        "item ו־total_cents, ו־evidence עם מזהי המקורות catalog, inventory ו־promotion (הנחה יכולה להיות null). אם אין "
        "מוצר מתאים, כל שלושת השדות הראשיים הם null.")
    inputs = {"as_of_day": as_of, "latest_delivery_day": latest_delivery, "budget_cents": budget,
              "requested_features": required_features, "minimum_warranty_months": minimum_warranty,
              "catalog": listings, "inventory": inventory, "promotions": promotions}
    expected = {"item": best[1], "total_cents": best[0], "evidence": best[2]} if best else dict.fromkeys(
        ("item", "total_cents", "evidence"))
    return Draft(prompt, inputs, expected, {"evidence": "grounding"})


def release_compatibility(rng, difficulty, language):
    tier = level(difficulty)
    runtime = rng.randint(9, 13)
    abi = rng.randint(1, 4)
    cutoff = rng.randint(5, 9)
    versions = sorted({(rng.randint(1, 3), minor, rng.randrange(4))
                       for minor in rng.sample(range(1, 16), 6 + tier)})
    registry, documentation, advisories, eligible = [], [], [], []
    for index, version_tuple in enumerate(versions):
        version = ".".join(map(str, version_tuple))
        registry.append({"source": f"release-{index}", "version": version, "published_day": rng.randint(1, 10),
                         "channel": rng.choice(["stable", "stable", "preview"]), "withdrawn": rng.random() < .18})
        compat = {"source": f"compat-{index}", "version": version, "min_runtime": runtime + rng.randint(-3, 2),
                  "peer_abi": rng.sample(list(range(1, 5)), 2 + tier) if tier else list(range(1, 5))}
        documentation.append(compat)
        if tier == 2 and rng.random() < .4:
            advisories.append({"source": f"advisory-{index}", "version": version, "published_day": rng.randint(2, 10),
                               "resolved_day": rng.choice([None, rng.randint(11, 13), rng.randint(10, 15)])})
    for version_tuple, release, compatibility in zip(versions, registry, documentation):
        version = release["version"]
        advisories_in_effect = [entry for entry in advisories if entry["version"] == version
                                and entry["published_day"] <= cutoff
                                and (entry["resolved_day"] is None or entry["resolved_day"] > cutoff)]
        if (release["published_day"] <= cutoff and release["channel"] == "stable" and not release["withdrawn"]
                and compatibility["min_runtime"] <= runtime and abi in compatibility["peer_abi"]
                and not advisories_in_effect):
            eligible.append((version_tuple, version, release["source"], compatibility["source"]))
    rng.shuffle(registry)
    rng.shuffle(documentation)
    best = max(eligible, default=None)
    prompt = translated(language,
        "Choose the highest compatible release in these synthetic package records as of cutoff_day. Compare numeric "
        "major/minor/patch tuples, not strings or upload recency. Require stable, published by cutoff, not withdrawn, "
        "min_runtime <= target_runtime, and target_peer_abi supported. An advisory published by cutoff with no resolution "
        "by cutoff excludes the release. Return compatible_versions in descending version order, version as the best or null, "
        "and evidence as an object with release and compatibility source IDs for the chosen version, or null.",
        "בחרו את הגרסה התואמת הגבוהה ביותר של החבילה הסינתטית נכון ל־cutoff_day. השוו מספרי גרסה כרכיבים מספריים "
        "לפי הסדר ולא כמחרוזת או לפי תאריך ההעלאה. נדרשת גרסה יציבה שפורסמה עד המועד, לא נמשכה, עם min_runtime שאינו "
        "גבוה מ־target_runtime ותמיכה ב־target_peer_abi. התראה שפורסמה עד המועד ולא נפתרה עד המועד פוסלת את הגרסה. "
        "החזירו compatible_versions בסדר יורד, version עם הגרסה הטובה ביותר או null, ו־evidence עם מזהי מקורות release "
        "ו־compatibility לגרסה הנבחרת או null.")
    inputs = {"cutoff_day": cutoff, "target_runtime": runtime, "target_peer_abi": abi,
              "package": f"synthetic-lib-{rng.randint(100, 999)}", "registry": registry,
              "compatibility": documentation, "advisories": advisories}
    expected = {"compatible_versions": [row[1] for row in sorted(eligible, reverse=True)],
                "version": best[1] if best else None,
                "evidence": {"release": best[2], "compatibility": best[3]} if best else None}
    return Draft(prompt, inputs, expected, {"compatible_versions": "completeness", "evidence": "grounding"})


def _independent_findings(reports, cutoff, minimum_rank):
    latest = {}
    for report in sorted(reports, key=lambda item: item["day"]):
        if report["day"] <= cutoff and report["kind"] == "primary" and report["rank"] >= minimum_rank:
            latest[report["origin"]] = report
    if not latest:
        return {True: [], False: []}
    rank = max(report["rank"] for report in latest.values())
    return {side: sorted(report["source"] for report in latest.values()
                         if report["rank"] == rank and report["observed"] == side) for side in (True, False)}


def source_conflicts(rng, difficulty, language):
    tier = level(difficulty)
    cutoff = rng.randint(5, 10)
    minimum_rank = 2 + (tier == 2)
    minimum_origins = 1 + (tier > 0)
    subject = rng.choice(["station certified", "permit active", "inspection valid"])
    origins = identifiers(rng, "institute-", 3 + tier)
    reports = [{"source": f"source-{index}", "origin": origin, "day": rng.randint(1, cutoff + 2),
                "kind": rng.choice(["primary", "primary", "primary", "secondary"]),
                "rank": rng.choice([2, 3, 3, 4]), "observed": rng.choice([True, False])}
               for index, origin in enumerate(origins)]
    if tier > 0 and rng.random() < .5:
        position = rng.choice([True, False])
        for report in rng.sample(reports, 2):
            report.update(day=cutoff, kind="primary", rank=4, observed=position)
    original = rng.choice(reports)
    reports.append({**original, "source": "syndicated", "kind": "secondary", "day": cutoff})
    if tier > 0:
        reports.append({**original, "source": "correction", "kind": "primary", "day": original["day"] + 1,
                        "observed": not original["observed"]})
    sides = _independent_findings(reports, cutoff, minimum_rank)
    if sides[True] and sides[False]:
        verdict = "conflict"
    elif len(sides[True]) >= minimum_origins:
        verdict = "supported"
    elif len(sides[False]) >= minimum_origins:
        verdict = "refuted"
    else:
        verdict = "insufficient"
    rng.shuffle(reports)
    prompt = translated(language,
        "Assess the claim in these synthetic reports as of cutoff_day. Keep only primary reports at or above "
        "minimum_rank, use each origin's latest qualifying report, then keep those at the greatest remaining rank. "
        "If both sides remain the verdict is conflict. If only one side remains with at least minimum_origins reports, "
        "use supported or refuted. Otherwise use insufficient. Return verdict, supports and refutes (each a sorted "
        "array of source IDs retained for that side, including when evidence is insufficient).",
        "העריכו את הטענה לפי הדוחות הסינתטיים עד cutoff_day כולל. בחרו רק דוחות ראשוניים בדירוג של לפחות minimum_rank, "
        "שמרו את הדוח הכשיר החדש ביותר של כל גוף, ואז שמרו את הדוחות בעלי הדירוג הגבוה ביותר שנותר. אם שני צדדים "
        "נשארו, התוצאה היא conflict. אם נותר צד אחד עם לפחות minimum_origins דוחות, התוצאה היא supported או refuted. "
        "אחרת התוצאה היא insufficient. החזירו verdict, supports ו־refutes, מערכים ממוינים של מזהי המקורות שנשארו בצד "
        "המתאים, גם כשהראיות אינן מספיקות.")
    return Draft(prompt, {"claim": subject, "cutoff_day": cutoff, "minimum_rank": minimum_rank,
                          "minimum_origins": minimum_origins, "reports": reports},
                 {"verdict": verdict, "supports": sides[True], "refutes": sides[False]},
                 {"supports": "grounding", "refutes": "grounding"})


def multi_source_join(rng, difficulty, language):
    tier = level(difficulty)
    cutoff = rng.randint(9, 14)
    facilities, grants, payments, reversals = [], [], [], []
    sites_to_check = identifiers(rng, "facility-", 4 + tier)
    featured_site = rng.choice(sites_to_check) if rng.random() < (0.55 if not tier else 0.33) else None
    for index, site in enumerate(sites_to_check):
        facilities.append({"source": f"license-{index}", "facility": site, "region": rng.choice(["core", "core", "other"]),
                           "valid_until": cutoff + rng.randint(-3, 5)})
        grant = f"grant-{rng.randint(100, 999)}-{index}"
        grants.append({"source": f"grant-register-{index}", "grant": grant, "facility": site,
                       "status": rng.choice(["approved", "approved", "pending"]), "decision_day": rng.randint(2, 10)})
        if site == featured_site:
            facilities[-1].update(region="core", valid_until=cutoff + rng.randint(0, 5))
            grants[-1].update(status="approved", decision_day=rng.randint(2, cutoff))
        for event in range(1 + tier):
            payment = f"pay-{index}-{event}"
            amount = rng.randint(30, 140)
            payments.append({"source": payment, "grant": grant, "day": rng.randint(3, 16), "gross": amount,
                             "fee": rng.randint(1, 10) if tier else 0, "status": rng.choice(["settled", "settled", "pending"])})
            if tier == 2 and rng.random() < .5:
                reversals.append({"source": f"reverse-{index}-{event}", "payment": payment,
                                  "day": payments[-1]["day"] + rng.randint(1, 3)})
            if site == featured_site and event == 0:
                payments[-1].update(day=rng.randint(grants[-1]["decision_day"], cutoff), status="settled")
                if reversals and reversals[-1]["payment"] == payment:
                    reversals[-1]["day"] = cutoff + rng.randint(1, 5)
    sites = {row["facility"]: row for row in facilities if row["region"] == "core" and row["valid_until"] >= cutoff}
    approvals = {row["grant"]: row for row in grants if row["facility"] in sites and row["status"] == "approved"
                 and row["decision_day"] <= cutoff}
    reversed_payments = {row["payment"] for row in reversals if row["day"] <= cutoff}
    net_total, included = 0, {}
    for payment in payments:
        grant = approvals.get(payment["grant"])
        if (grant and grant["decision_day"] <= payment["day"] <= cutoff and payment["status"] == "settled"
                and payment["source"] not in reversed_payments):
            net_total += payment["gross"] - payment["fee"]
            included[payment["source"]] = {"grant_register": grant["source"], "license": sites[grant["facility"]]["source"]}
    for records in (facilities, grants, payments, reversals):
        rng.shuffle(records)
    prompt = translated(language,
        "Reconcile these independent synthetic registers to report money paid to facilities in region core whose license "
        "is valid at cutoff_day. Include only settled transfers on or before cutoff for approved grants. Their payment day "
        "must be on or after the grant's decision day. Disregard any transfer reversed by cutoff. Subtract each included transfer's "
        "fee from its gross. Return net_total and included, an object keyed by included payment source with associated grant_register "
        "and license source IDs. Use an empty object when none qualify.",
        "הצליבו את הרשומות הסינתטיות העצמאיות לחישוב התשלומים ששולמו למתקנים באזור core עם רישיון בתוקף ב־cutoff_day. "
        "כללו רק העברות settled עד מועד החיתוך עבור מענקים מאושרים. תאריך התשלום חייב להיות ביום ההחלטה או אחריו. "
        "השמיטו העברות שבוטלו עד המועד. הפחיתו את העמלה מסכום הברוטו. החזירו net_total ו־included, אובייקט שממופה "
        "ממזהה מקור התשלום שנכלל למזהי המקורות grant_register ו־license. אם אף תשלום לא עומד בתנאים, החזירו אובייקט ריק.")
    return Draft(prompt, {"cutoff_day": cutoff, "licensing": facilities, "grant_registry": grants,
                          "payments": payments, "reversals": reversals},
                 {"net_total": net_total, "included": included}, {"included": "grounding"})


def information_gap(rng, difficulty, language):
    tier = level(difficulty)
    cutoff = rng.randint(8, 14)
    periods = identifiers(rng, "period-", 2 + tier)
    metrics = ["visits", "completed", "refunds"][:2 + (tier == 2)]
    publisher = identifiers(rng, "stat-office-", 1)[0]
    complete_metrics = set(rng.sample(metrics, rng.choice([0, 0, 1, 1, 2])))
    accepted_by_key, records = {}, []
    for metric, period in ((metric, period) for metric in metrics for period in periods):
        choices = ["confirmed", "confirmed", "unverified", "absent"] + (["conflict"] if tier else [])
        case = "confirmed" if metric in complete_metrics else rng.choice(choices)
        count = rng.randint(16, 450)
        template = {"metric": metric, "period": period, "publisher": publisher, "day": cutoff - 1, "value": count}
        if case == "absent":
            continue
        if case in {"confirmed", "conflict"}:
            records.append({**template, "status": "final", "source": f"primary-{metric}-{period}"})
            if case == "conflict":
                records.append({**template, "status": "final", "value": count + rng.randint(1, 100),
                                "source": f"conflict-{metric}-{period}"})
        records.append({**template, "status": "estimate", "publisher": "other", "value": count + rng.randint(10, 170),
                        "source": f"estimate-{metric}-{period}"})
        if tier == 2:
            records.append({**template, "status": "final", "day": cutoff + 1, "source": f"future-{metric}-{period}"})
    observed, gaps, totals = {}, {}, {}
    for metric in metrics:
        observed[metric], gaps[metric] = {}, {}
        for period in periods:
            candidates = [row for row in records if row["metric"] == metric and row["period"] == period and row["day"] <= cutoff]
            accepted = [row for row in candidates if row["publisher"] == publisher and row["status"] == "final"]
            numbers = {row["value"] for row in accepted}
            if len(numbers) == 1:
                accepted_by_key[metric, period] = next(iter(numbers))
                observed[metric][period] = sorted(row["source"] for row in accepted)
            else:
                gaps[metric][period] = "conflict" if numbers else "unverified" if candidates else "absent"
        totals[metric] = None if gaps[metric] else sum(accepted_by_key[metric, period] for period in periods)
    rng.shuffle(records)
    prompt = translated(language,
        "Compute totals by metric across the listed periods using these synthetic statistics. Only final records by "
        "official_publisher dated by cutoff_day are authoritative. For a metric and period, different official final values "
        "mean conflict. If there is no official final value use unverified if any record exists by cutoff for that pair, "
        "or absent if none. Any unresolved period makes that metric total null. Return totals (every metric to total or null), "
        "gaps (every metric to an object mapping only unresolved periods to their reason), and evidence (every metric to "
        "an object mapping only resolved periods to sorted agreeing official source IDs). Use empty objects where appropriate.",
        "חשבו סכומים לפי מדד על פני כל התקופות הרשומות בנתונים הסינתטיים. רק רשומות final מאת official_publisher "
        "שפורסמו עד cutoff_day הן מוסמכות. ערכים סופיים שונים למדד ותקופה מסמנים conflict. אם אין ערך סופי מוסמך "
        "ויש רשומה כלשהי לצמד עד המועד החזירו unverified, ואם אין אף רשומה החזירו absent. אי־ודאות באחת התקופות "
        "מחייבת סכום null לאותו מדד. החזירו totals לכל מדד, gaps עם סיבות רק לתקופות חסרות בכל מדד, ו־evidence עם "
        "מערכי מזהי מקורות מוסמכים ממוינים רק לתקופות שאומתו בכל מדד. השתמשו באובייקטים ריקים לפי הצורך.")
    return Draft(prompt, {"cutoff_day": cutoff, "periods": periods, "metrics": metrics,
                          "official_publisher": publisher, "records": records},
                 {"totals": totals, "gaps": gaps, "evidence": observed},
                 {"gaps": "completeness", "evidence": "grounding"})


FAMILIES = (
    Family(6, "product-availability", "research", product_availability, components=("integrations/", "backend/chat_research.py")),
    Family(7, "release-compatibility", "research", release_compatibility, components=("integrations/", "lab/")),
    Family(8, "source-conflicts", "research", source_conflicts, components=("integrations/", "memory/")),
    Family(9, "multi-source-research", "research", multi_source_join, components=("integrations/", "backend/chat_research.py")),
    Family(10, "research-information-gap", "research", information_gap, components=("integrations/", "memory/")),
)
