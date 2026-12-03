"""Deterministic evidence checks; every source and statement in this file is synthetic."""

from datetime import date
import unittest

from integrations.research_evidence import assess, cache_age, needs_search, render_answer


DAY = date(2025, 2, 14)


def source(i, excerpt, **fields):
    return {"id": f"S{i}", "title": "Catalogue", "url": f"https://catalogue{i}.example.org/items",
            "excerpt": excerpt, "retrieved_at": DAY.isoformat() + "T11:58:00Z", "relevance": 3, **fields}


def model_claim(source, text, quote):
    return {"text": text, "source": source["id"], "quote": quote}


class ResearchEvidenceTests(unittest.TestCase):
    def test_corroboration_keeps_exact_peer_span_and_rejects_wrong_or_copied_evidence(self):
        question = "When did the Northport bridge open?"
        a = source(1, "Northport Bridge opened in 1984.", url="https://local.example/bridge")
        quote = "Traffic began crossing Northport Bridge in 1984."
        b = source(2, "Transport history. " + quote, url="https://journal.example/transport")
        claim = model_claim(a, a["excerpt"], a["excerpt"])
        claim["corroboration"] = {"source": "S2", "quote": quote}
        result = assess(question, [a, b], [claim], require_corroboration=True)
        self.assertEqual(result["status"], "supported")
        anchor = result["findings"][0]["corroboration"]
        self.assertEqual(b["excerpt"][anchor["start"]:anchor["end"]], quote)
        self.assertIn("[S1] [S2]", render_answer(question, [a, b], result))
        for blocked in (
            dict(b, url="https://news.local.example/bridge"), dict(b, url="https://web.archive.org/web/page"),
            dict(b, url="https://web.archive.org/web/20071202030405/https://press.local.example/report"),
            dict(b, excerpt="Traffic began crossing Northport Bridge in 1985."), dict(b, excerpt=a["excerpt"]),
            dict(b, excerpt="False claim: " + quote),
        ):
            with self.subTest(peer=blocked):
                self.assertEqual(assess(question, [a, blocked], [claim], require_corroboration=True)["status"], "partial")
        del claim["corroboration"]
        self.assertEqual(assess(question, [a, b], [claim], require_corroboration=True)["status"], "partial")

    def test_news_and_weather_check_subject_day_and_kind_before_using_a_passage(self):
        from integrations.research_relevance import live_passage, live_topic

        for documentary in ("Find sources on the history of BBC News", "Search for how rain forms",
                            "Look up the film Rain", "Read https://example.org/news/today"):
            self.assertIsNone(live_topic(documentary))
        today = DAY.isoformat()
        report = source(1, "Northport opened its ferry terminal.", published_at=today)
        self.assertEqual(live_passage("Latest news about Northport", report, DAY), report["excerpt"])
        for wrong in (dict(report, updated_at=today, published_at="2017-01-01"),
                      dict(report, excerpt="Southport opened its ferry terminal."),
                      dict(report, excerpt="Northport opened the terminal in 1982."),
                      dict(report, url="https://en.wikipedia.org/wiki/Northport"),
                      dict(report, title="Northport (television series)")):
            self.assertIsNone(live_passage("Latest news about Northport", wrong, DAY))

        for query, passage, acceptable in (
            ("Weather in Ashdod today?", "Ashdod should reach 20 °C tomorrow.", False),
            ("Weather in Ashdod tomorrow?", "Ashdod should reach 20 °C tomorrow.", True),
            ("Weather in Ashdod tomorrow?", "Ashdod should reach 20 °C on 2025-02-15.", True),
            ("Weather in Ashdod today?", "Ashdod is usually around 20 °C.", False),
            ("Weather in Ashdod today?", "Ashdod is currently 20 °C.", True),
            ("מה המזג אוויר באשדוד היום?", "באשדוד היום צפויות 20 מעלות.", True),
            ("Did it rain in Ashdod today?", "Today in Ashdod it reached 20 °C.", False),
        ):
            with self.subTest(query=query, passage=passage):
                row = dict(report, excerpt=passage)
                self.assertEqual(live_passage(query, row, DAY), passage if acceptable else None)

    def test_current_lookup_matches_the_requested_subject_on_the_read_page(self):
        from integrations.research_relevance import discovery_match

        query = "What are the current opening hours of Cedar Observatory?"
        self.assertFalse(discovery_match(query, source(1, "Cedar Cafe opening hours are ten to six.")))
        self.assertTrue(discovery_match(query, source(1, "Cedar Observatory opens at ten.")))
        query = "What is the latest count in the brown bird census?"
        self.assertTrue(discovery_match(query, source(1, "The bird census counted 17 brown thrushes.")))
        self.assertFalse(discovery_match(query, source(1, "The pottery exhibition counted 17 teapots.")))
        query = "Who is the prime minister of New Zealand?"
        self.assertFalse(discovery_match(query, source(1, "Meet the prime minister of the United Kingdom.")))
        self.assertTrue(discovery_match(query, source(1, "The prime minister of New Zealand addresses parliament.")))

    def test_event_date_excerpt_retains_action_and_day_beyond_matching_title(self):
        from integrations.research import extract_excerpt

        query = "On what date did North Grove Hall open?"
        context = "North Grove Hall has a spacious hall and exhibition gallery. " * 20
        statement = "The building was inaugurated on 12 June 1982."
        body = context + "The 1957 design remains in the archive. " + statement + " Interior maps. " * 40
        excerpt, _ = extract_excerpt({"text": body}, query, limit=240)
        self.assertIn(statement, excerpt)
        self.assertIn(excerpt, body)

    def test_requested_edition_prefers_its_result_over_an_earlier_winner(self):
        from integrations.research import extract_excerpt

        query = "Who won the 1997 Red Valley Cup final?"
        old = "The lower valley team won the 1982 Red Valley Cup final. "
        actual = "Bears beat Badgers on penalties - 1997"
        page = "A catalogue of Red Valley Cup finals" + (old * 30) + "\n" + actual + "\n" + ("Gallery. " * 40)
        excerpt, _ = extract_excerpt({"text": page}, query, limit=240)
        self.assertIn(actual, excerpt)
        story = "The 1997 edition featured the defending champions. " + ("Program details. " * 90)
        result = "Badgers won the Red Valley Cup after a close final."
        excerpt, _ = extract_excerpt({"text": story + result, "title": "1997 Red Valley Cup final"}, query, limit=240)
        self.assertIn(result, excerpt)

    def test_omitted_text_requires_unique_literal_span_and_preserves_negation(self):
        from integrations.research import _anchored_claim

        claim = {"source": "S1", "text": "The games took place in Glenwood in 1994.",
                 "quote": "The 1994 games…took place in Glenwood."}
        question = "When did the games take place in Glenwood?"
        passage = "The 1994 games, held in June, took place in Glenwood."
        self.assertEqual(_anchored_claim(dict(claim), question, {"S1": passage})["quote"], passage)
        for invalid in (passage + " " + passage, passage.replace(", held in June,", " never"),
                        passage.replace(", held in June,", "x" * 455)):
            self.assertIsNone(_anchored_claim(dict(claim), question, {"S1": invalid}))

    def test_only_a_requested_edition_can_be_scoped_by_its_own_article_title(self):
        from integrations.research import _anchored_claim

        quote = "Alder won against Cedar in the final."
        claim = {"text": "Alder won the 1981 Valley Cup against Cedar.", "source": "S2", "quote": quote}
        docs = {"S2": quote}
        title = {"S2": "1981 Valley Cup final"}
        self.assertIsNotNone(_anchored_claim(dict(claim), "Who won the 1981 Valley Cup final?", docs, title))
        self.assertIsNone(_anchored_claim(dict(claim), "Who won the 1981 Valley Cup final?", docs, {"S2": "1982 Valley Cup final"}))
        self.assertIsNone(_anchored_claim(dict(claim), "In which year was the Valley Cup inaugurated, 1981 or 1982?", docs, title))
        self.assertIsNone(_anchored_claim(dict(claim), "Who won the 1981 Valley Cup final?", docs, {"S2": "1981 weather archive"}))

    def test_authorship_excerpt_preserves_byline_instead_of_a_reviewers_name(self):
        from integrations.research import extract_excerpt

        byline = "Hidden Vale is a historical novel by the writer C. M. North."
        text = byline + " The port town. " * 100 + "Many critics wrote about the novel Hidden Vale."
        excerpt, _ = extract_excerpt({"text": text}, "Who wrote the novel Hidden Vale?", limit=160)
        self.assertIn(byline, excerpt)
        self.assertIn(excerpt, text)

    def test_bounded_verifier_keeps_source_context_and_can_drop_irrelevant_navigation(self):
        import json
        from models import RunBudget
        from integrations.research import _fit_verification

        roots = [source(1, "Cedar elected Vale. The decision is subject to review."),
                 source(2, "Vale received the Cedar appointment."),
                 source(3, "An earlier Cedar election was disputed and overturned."),
                 source(4, "Navigation only. " * 180)]
        claims = [model_claim(roots[0], "Cedar elected Vale.", "Cedar elected Vale.")]
        peer = {"source": "S2", "start": 0, "end": len(roots[1]["excerpt"]), "quote": roots[1]["excerpt"]}
        options = [[peer]]
        old = {"claims": [{**claims[0], "other_publisher_passages": [{"candidate": 0, **peer}]}],
               "source_context": roots, "as_of_utc": "2026-12-02"}
        budget = RunBudget(max_tokens=1800)
        _, _, system, fitted = _fit_verification("Who did Cedar elect?", claims, options, roots, budget,
                                                  False, "X" * 3000, old)
        encoded = json.dumps(fitted, ensure_ascii=False, separators=(",", ":"))
        self.assertLessEqual(64 + len(system.encode()) + len(encoded.encode()) + 120, budget.max_tokens)
        self.assertIn("subject to review", encoded)
        self.assertIn("disputed and overturned", encoded)
        self.assertNotIn("Navigation only", encoded)

    def test_result_and_event_year_must_fit_one_literal_quote(self):
        from integrations.research import _anchored_claim
        query = "Who won the 1981 Valley Cup?"
        quote = "Cedar won against Alder."
        passage = "In the 1981 Valley Cup final, the score was tied. " + quote
        row = {"text": "Cedar won the 1981 Valley Cup against Alder.", "source": "S1", "quote": quote}
        self.assertEqual(_anchored_claim(dict(row), query, {"S1": passage})["quote"], passage)
        self.assertIsNone(_anchored_claim(dict(row), query, {"S1": "Last updated 1981. " + quote}))

    def test_current_dated_value_beats_stale_table_without_model(self):
        first = source(1, "As of 2021-04-15, Lake-81 costs USD 18.")
        fresh = source(2, "As of 2025-02-14, Lake-81 costs USD 26.")
        query = 'What is the price of "Lake-81" today?'
        result = assess(query, [first, fresh], [], as_of=DAY)
        self.assertEqual(result["status"], "supported")
        row, = result["findings"]
        self.assertEqual((row["source"], row["kind"]), ("S2", "explicit"))
        self.assertEqual(fresh["excerpt"][row["start"]:row["end"]], row["quote"])
        self.assertIn("USD 26. [S2]", render_answer(query, [first, fresh], result))

    def test_stale_stock_and_undated_price_are_partial_even_if_model_agrees(self):
        old = source(1, "As of 2018-01-12, Lake-81 costs USD 18.")
        other = source(2, "Lake-81 may be pre-ordered.", updated_at=DAY.isoformat())
        query = "Can I order Lake-81 today and what is the price?"
        row = model_claim(old, "You can order Lake-81 for USD 18.", "Lake-81 costs USD 18.")
        result = assess(query, [old, other], [row], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertTrue(any(g["reason"] == "current_observation_missing" for g in result["gaps"]))
        answer = render_answer(query, [old, other], result)
        self.assertIn("USD 18", answer)
        self.assertNotIn(row["text"], answer)

    def test_conflicting_prices_and_copied_pages_are_distinct_checks(self):
        first = source(1, "As of 2025-02-14, Lake-81 costs USD 26.")
        other = source(2, "As of 2025-02-14, Lake-81 costs USD 92.")
        mirror = source(3, first["excerpt"].replace(" ", "  "))
        for query in ('What is the price of "Lake-81"?', 'מה המחיר של "Lake-81"?'):
            result = assess(query, [first, other, mirror], [], as_of=DAY)
            self.assertEqual(result["status"], "partial")
            self.assertIn({"field": "price", "sources": ["S1", "S2"]}, result["conflicts"])
            self.assertEqual(result["duplicates"], [{"source": "S3", "same_as": "S1"}])
            self.assertNotIn("S3", [f["source"] for f in result["findings"]])
            self.assertIn("[S1] [S2]", render_answer(query, [first, other, mirror], result))

    def test_stock_and_eligibility_require_the_polarity_of_the_complete_source_sentence(self):
        for query, passage, claim, quote in (
            ("Is Alder Paper in stock today?", "As of 2025-02-14, Alder Paper is not currently in stock.",
             "Alder Paper is in stock.", "in stock."),
            ("Are graduates eligible?", "Graduates are not yet eligible.", "Graduates are eligible.", "eligible."),
            ("האם בוגרים זכאים?", "בוגרים אינם זכאים.", "בוגרים זכאים.", "זכאים."),
            ("Are members eligible?", "Members are eligible only if the annual review is complete.",
             "Members are eligible.", "Members are eligible"),
            ("Are members eligible?", "It is unclear whether members are eligible.",
             "Members are eligible.", "members are eligible."),
            ("Are graduates eligible?", "Graduates are not ineligible.", "Graduates are ineligible.", "ineligible."),
        ):
            with self.subTest(claim=claim):
                row = source(1, passage)
                result = assess(query, [row], [model_claim(row, claim, quote)], as_of=DAY)
                self.assertEqual(result["status"], "partial")
                self.assertTrue(all(x["kind"] == "excerpt" for x in result["findings"]))
                correct = model_claim(row, passage, passage)
                self.assertEqual(assess(query, [row], [correct], as_of=DAY)["status"], "supported")

    def test_agreeing_and_conflicting_negations_are_distinct_with_matching_scope(self):
        one = source(1, "Alder graduates are not currently eligible.")
        two = source(2, "Alder graduates are ineligible.")
        self.assertEqual(assess("Are graduates eligible?", [one, two], [], as_of=DAY)["conflicts"], [])
        three = source(3, "Alder graduates are eligible.")
        check = assess("Are graduates eligible?", [one, two, three], [], as_of=DAY)
        self.assertIn({"field": "eligibility", "sources": ["S1", "S3"]}, check["conflicts"])
        other = source(4, "Oak graduates are eligible.")
        self.assertEqual(assess("Are graduates eligible?", [one, other], [], as_of=DAY)["conflicts"], [])

        dated = source(1, "As of 2025-02-14, Cedar is in stock. As of 2025-02-14, Alder is not in stock.")
        quote = dated["excerpt"].split(". ")[0]
        result = assess('Is "Cedar" in stock today?', [dated], [model_claim(dated, quote, quote)], as_of=DAY)
        self.assertEqual(result["status"], "supported")

    def test_partial_scope_and_unverifiable_condition_are_visible_in_hebrew(self):
        first = source(1, "מדריך הדגם Lake-81 זמין לציבור.")
        second = source(2, "נכון ל־2025-02-14, Lake-18 קיים במלאי.")
        query = 'האם "Lake-81" קיים במלאי וניתן להזמין היום?'
        claim = model_claim(second, "הדגם קיים במלאי.", "Lake-18 קיים במלאי.")
        result = assess(query, [first, second], [claim], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertIn("אפשרות להזמין", render_answer(query, [first, second], result))
        self.assertTrue(needs_search(query, [first, second]))

    def test_adjacent_offer_date_does_not_date_the_claim(self):
        row = source(1, "As of 2025-02-14, Lake-81 costs USD 27. Lake-18 costs USD 16.")
        query = "What is the price of Lake-18 today?"
        claim = model_claim(row, "Lake-18 costs USD 16.", "Lake-18 costs USD 16.")
        self.assertEqual(assess(query, [row], [claim], as_of=DAY)["status"], "partial")

    def test_preorder_does_not_verify_orderability_even_with_fresh_date(self):
        row = source(1, "As of 2025-02-14, Lake-81 can be pre-ordered. General release date is unknown.")
        query = "Can I order Lake-81 today?"
        claim = model_claim(row, "You can order Lake-81.", row["excerpt"])
        self.assertEqual(assess(query, [row], [claim], as_of=DAY)["status"], "partial")

    def test_preference_does_not_become_a_required_technical_constraint(self):
        row = source(1, "The protocol is documented in appendix G.")
        query = "Which appendix documents the protocol? Preferably include the release version."
        claim = model_claim(row, "Appendix G.", row["excerpt"])
        self.assertEqual(assess(query, [row], [claim], as_of=DAY)["status"], "supported")

    def test_ttl_for_stable_and_mixed_topic(self):
        self.assertEqual(cache_age("Show the historical geology manual"), 900)
        for query in ("Check the manual for the latest figures", "Compare prices in the manual",
                      "Find the fees in the documentation", "Check the manual for service charges",
                      "מה התעריף לפי המפרט?", "מחיר ושעות מלאי", "unclassified request"):
            self.assertEqual(cache_age(query), 0)

    def test_reference_instant_is_not_an_entity_and_mixed_time_keeps_today(self):
        archived = source(1, "As of 2021-01-12, Lake-81 costs USD 18.")
        query = "As at 2025-02-14T09:00:03+00:00, what was its original price, and what is the price today?"
        result = assess(query, [archived], [model_claim(archived, "It costs USD 18.", archived["excerpt"])], as_of=DAY)
        self.assertFalse(any("literal" in c for c in result["constraints"]))
        self.assertIn({"reason": "current_observation_missing", "date": "2025-02-14"}, result["gaps"])
        self.assertEqual(result["status"], "partial")

    def test_an_older_comparison_date_cannot_validate_todays_price(self):
        old = source(1, "As of 2018-04-12, Lake-81 costs USD 17.")
        query = "Compare the price of Lake-81 today with the price as of 2018-04-12."
        invented = model_claim(old, "Today Lake-81 costs USD 17.", old["excerpt"])
        result = assess(query, [old], [invented], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertNotIn(invented["text"], render_answer(query, [old], result))
        history = model_claim(old, old["excerpt"], old["excerpt"])
        result = assess(query, [old], [history], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["findings"][0]["kind"], "interpretation")

    def test_anchored_price_remains_useful_when_stock_is_unknown(self):
        current = source(1, "As of 2025-02-14, Lake-81 costs USD 26.")
        query = 'What is the price of "Lake-81" and is it in stock?'
        price = model_claim(current, "Lake-81 costs USD 26.", current["excerpt"])
        result = assess(query, [current], [price], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertEqual([r["kind"] for r in result["findings"]], ["interpretation"])
        answer = render_answer(query, [current], result)
        self.assertIn("Lake-81 costs USD 26. [S1]", answer)
        self.assertIn("Still unverified — stock", answer)

    def test_mark_partial_if_any_checked_claim_was_dropped(self):
        src = source(1, "Lake-81 is an experimental sample.")
        rows = [model_claim(src, src["excerpt"], src["excerpt"]), model_claim(src, "It is a certified release.", "Certified release.")]
        result = assess("How is Lake-81 described?", [src], rows, as_of=DAY)
        self.assertEqual((result["status"], len(result["findings"])), ("partial", 1))
        self.assertIn({"reason": "incomplete_support"}, result["gaps"])

    def test_two_compared_models_keep_their_own_context_and_cost(self):
        rows = [source(1, "As of 2025-02-14, Lake-81 costs USD 26."), source(2, "As of 2025-02-14, Lake-18 costs USD 31.")]
        query = 'Compare the prices for "Lake-81" and "Lake-18" today.'
        proposals = [model_claim(r, r["excerpt"], r["excerpt"]) for r in rows]
        result = assess(query, rows, proposals, as_of=DAY)
        self.assertEqual(result["status"], "supported")
        proposals[0]["text"] = proposals[0]["text"].replace("Lake-81", "Lake-18")
        changed = assess(query, rows, proposals, as_of=DAY)
        self.assertEqual(changed["status"], "partial")
        self.assertNotIn(proposals[0]["text"], render_answer(query, rows, changed))

    def test_unrelated_sports_summary_cannot_complete_multipart_question(self):
        summary = "The Ibis scored three goals."
        row = source(1, summary)
        query = "How many goals were scored, and what is the ticket price today?"
        self.assertEqual(assess(query, [row], [], as_of=DAY, score_summary=summary)["status"], "partial")


class PartialVerifierTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_verdict_can_verify_only_an_explicit_subset(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from integrations.research import _supported_claims

        rows = [{"text": "It is available now.", "source": "S1", "quote": "Price to be announced."},
                {"text": "Price pending.", "source": "S2", "quote": "Price confirmation is pending."}]
        gateway = SimpleNamespace(generate=AsyncMock())
        for indexes, accepted in (([1], True), ([True], False), ([1, 1], False), ([2], False), ("1", False)):
            with self.subTest(indexes=indexes):
                verdict = json.dumps({"supported": False, "supported_parts": indexes})
                gateway.generate.return_value = SimpleNamespace(text=verdict, simulated=False)
                result = await _supported_claims(gateway, "What is on offer?", rows, None)
                expected = [dict(rows[1], partial=True)] if accepted else []
                self.assertEqual(result, expected)
                self.assertIs(gateway.generate.call_args.kwargs["allow_external"], False)


class RateCalculationTests(unittest.TestCase):
    def test_dated_unit_rate_multiplies_only_requested_units_and_retains_quote(self):
        from integrations.research_cost import rate_component
        item = source(1, "Schedules\nAs of 2025-02-14, Wind Studio costs USD 0.125 per request.")
        query = 'What is the total cost of 1,200 requests on the "Wind Studio" plan in USD?'
        result = rate_component(query, [item], DAY)
        self.assertEqual((result["kind"], result["quantity"], result["amount"], result["currency"]),
                         ("calculated", 1200, "150.000", "USD"))
        self.assertEqual(item["excerpt"][result["start"]:result["end"]], result["quote"])
        self.assertIn("1200 × USD 0.125 = USD 150.000", result["text"])
        hebrew = rate_component('כמה יעלו 15 שעות במסלול "River"?',
                                [source(1, "נכון ל־2025-02-14, River עולה ILS 1.45 לשעה.")], DAY)
        self.assertEqual(hebrew["amount"], "21.75")
        self.assertIn("רכיב שימוש", hebrew["text"])

    def test_unbound_operands_and_ambiguous_rates_do_not_generate_totals(self):
        from integrations.research_cost import rate_component
        question = 'How much would 30 GB cost on the "River" plan?'
        rate = "As of 2025-02-14, River costs EUR 0.09 per GB."
        item = source(1, rate)
        for change in ("How much would 30 GiB cost on the River plan?",
                       question.replace("30 GB", "30 GB and 60 requests"),
                       question.replace("River", "Bay"),
                       question.replace("the \"River\" plan", "the River plan in the Osaka region"),
                       question.replace("cost", "cost in CAD"),
                       question.replace("30 GB", "1.5 GB")):
            with self.subTest(change=change):
                self.assertIsNone(rate_component(change, [item], DAY))
        for evidence in ([source(1, rate.replace("2025", "2021"))],
                         [source(1, rate.replace("per GB.", "per GB after the minimum."))],
                         [source(1, rate.replace("EUR", "$"))],
                         [item, source(2, rate.replace("0.09", "0.07"))]):
            with self.subTest(evidence=evidence):
                self.assertIsNone(rate_component(question, evidence, DAY))
