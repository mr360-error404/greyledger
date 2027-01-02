import json
import pickle
import unittest
from datetime import date, datetime
from unittest.mock import Mock, patch

import numpy as np

from ipo import calls, ledger, model
from web import render


def at(time):
    return datetime.fromisoformat(f"2026-11-06T{time}:00+05:30")


class LoggingTests(unittest.TestCase):
    def run_log(self, times, previous=(), force=False):
        ipo = dict(slug="example", name="Example", listing="2026-11-06", status="Open")
        with patch.object(ledger, "datetime", wraps=datetime) as clock, \
                patch.object(ledger, "entries", return_value=list(previous)), \
                patch.object(ledger.pipeline, "all_ipos", return_value=[ipo]), \
                patch.object(ledger.pipeline, "analyze", return_value={}) as analyze, \
                patch.object(ledger, "record", return_value={}) as record, \
                patch.object(ledger, "_append") as append:
            clock.now.side_effect = [at(t) for t in times]
            written = ledger.log_live(progress=lambda _: None, force=force)
        return written, analyze, record, append

    def test_timestamp_is_analysis_completion(self):
        written, _, record, append = self.run_log(["08:30", "08:45"])
        self.assertEqual(written, 1)
        self.assertEqual(record.call_args.args[1], at("08:45"))
        append.assert_called_once()

    def test_analysis_crossing_cutoff_is_not_appended(self):
        for finished in ("09:00", "09:01"):
            with self.subTest(finished=finished):
                written, _, record, append = self.run_log(["08:59", finished], force=True)
                self.assertEqual(written, 0)
                record.assert_not_called()
                append.assert_not_called()

    def test_late_run_is_skipped_even_with_force(self):
        written, analyze, _, append = self.run_log(["15:13"], force=True)
        self.assertEqual(written, 0)
        analyze.assert_not_called()
        append.assert_not_called()

    def test_force_bypasses_recent_entry(self):
        previous = [dict(slug="example", logged_at=at("08:00").isoformat())]
        written, _, _, _ = self.run_log(["08:30", "08:40"], previous, force=True)
        self.assertEqual(written, 1)
        written, analyze, _, _ = self.run_log(["08:30"], previous)
        self.assertEqual(written, 0)
        analyze.assert_not_called()

    def test_cutoff_is_strict(self):
        for time, expected in (("08:59", True), ("09:00", False), ("15:13", False)):
            with self.subTest(time=time):
                self.assertEqual(ledger._before_listing(at(time).isoformat(), date(2026, 11, 6)), expected)


class PredictionTests(unittest.TestCase):
    def test_missing_gmp_has_no_listing_prediction_but_zero_is_valid(self):
        estimator = model.IPOModel()
        estimator.p_beat = None
        estimator.miss_low, estimator.miss_high = -2, 2
        estimator.p_pos = Mock()
        estimator.p_pos.predict_proba.return_value = np.array([[0.4, 0.6]])
        for gmp in (None, 0, 12):
            with self.subTest(gmp=gmp):
                features = model.feature_row(dict(gmp_pct=gmp), None, None)
                prediction = estimator.predict([features])[0]
                self.assertEqual(prediction["gain_mid"], gmp)
                for key in ("gain_low", "gain_high", "p_positive"):
                    self.assertEqual(prediction[key] is None, gmp is None)

    def test_sentiment_waits_for_ten_eligible_observations(self):
        rows = [dict(state="scored", gmp_pct=0, actual=i, sentiment=dict(overall=i / 10))
                for i in range(10)]
        for n in (3, 9):
            self.assertEqual(ledger.sentiment_test(rows[:n]), dict(n=n, rho=None, min_n=10))
        self.assertAlmostEqual(ledger.sentiment_test(rows)["rho"], 1)
        rows += [dict(state="waiting for listing", gmp_pct=0, actual=None, sentiment=dict(overall=1)),
                 dict(state="scored", gmp_pct=None, actual=0, sentiment=dict(overall=1))]
        self.assertEqual(ledger.sentiment_test(rows)["n"], 10)

    def test_no_gmp_home_keeps_rating_without_gain(self):
        ipo = dict(slug="example", name="Example", status="Open", open=None, close=None,
                   listing=None, prediction=dict(gain_mid=None),
                   verdict=dict(listing=dict(label="Moderate", score=55), long_term=dict(label="Risky")))
        html = render.home(dict(ipos=[ipo]), {}, None)
        self.assertIn("no GMP yet", html)
        self.assertIn("Moderate", html)
        self.assertIn("Risky", html)
        self.assertNotIn("+0.0%", html)


class CallTests(unittest.TestCase):
    def test_call_from_prediction(self):
        self.assertEqual(calls.call_for(0.5, 0.46), "flat")
        self.assertEqual(calls.call_for(-1.9, 0.40), "flat")
        self.assertEqual(calls.call_for(2.0, 0.53), "up")
        self.assertEqual(calls.call_for(9.4, 0.73), "up")
        self.assertEqual(calls.call_for(-3.0, 0.30), "down")
        self.assertIsNone(calls.call_for(None, None))

    def test_flat_call_scoring(self):
        flat = dict(call="flat", p_positive=0.46)
        self.assertTrue(calls.call_right(flat, 0.52))
        self.assertTrue(calls.call_right(flat, -2.0))
        self.assertFalse(calls.call_right(flat, 6.0))
        self.assertTrue(calls.call_right(dict(call="up", p_positive=0.7), 0.1))
        self.assertFalse(calls.call_right(dict(call="up", p_positive=0.7), 0.0))
        self.assertTrue(calls.call_right(dict(call="down", p_positive=0.3), 0.0))

    def test_old_entries_keep_the_original_rule(self):
        # Foodlink, logged before calls were stored: chance 46%, listed +0.52% -> still a miss
        self.assertFalse(calls.call_right(dict(p_positive=0.457), 0.52))
        self.assertTrue(calls.call_right(dict(p_positive=0.64), 2.21))
        self.assertIsNone(calls.call_right(dict(p_positive=None), 0.9))


class ListingModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(0)
        g = np.concatenate([rng.uniform(-8, -1, 20), rng.uniform(0.5, 60, 180)])
        main = [dict(gmp_pct=x, gain=x + e, sme=False) for x, e in zip(g, rng.normal(0, 4, 200))]
        sme = [dict(gmp_pct=x, gain=min(x + e, 90), sme=True) for x, e in zip(g, rng.normal(0, 12, 200))]
        cls.rows = main + sme
        cls.m = model.ListingModel().fit(cls.rows)

    def test_no_price_means_no_prediction(self):
        for missing in (None, float("nan")):
            self.assertEqual(set(self.m.predict(missing).values()), {None})

    def test_chance_rises_with_price_and_is_low_when_negative(self):
        ps = [self.m.predict(g)["p_positive"] for g in (-5, -1, 0, 1, 5, 20, 60)]
        self.assertEqual(ps, sorted(ps))
        self.assertLess(ps[0], 0.3)

    def test_sme_range_is_wider_and_never_above_the_cap(self):
        main, sme = self.m.predict(10), self.m.predict(10, sme=True)
        self.assertGreater(sme["gain_high"] - sme["gain_low"], main["gain_high"] - main["gain_low"])
        for g in (60, 90, 140):
            p = self.m.predict(g, sme=True)
            self.assertLessEqual(p["gain_mid"], 90)
            self.assertLessEqual(p["gain_high"], 90)
            self.assertLess(p["gain_low"], p["gain_mid"])
        self.assertEqual(self.m.predict(140)["gain_mid"], 140)  # mainboard has no such limit

    def test_zero_price_rows_and_sme_rows_do_not_teach_the_chance(self):
        extra = [dict(gmp_pct=0.0, gain=-20, sme=False)] * 100 + [dict(gmp_pct=10, gain=-20, sme=True)] * 100
        again = model.ListingModel().fit(self.rows + extra)
        self.assertAlmostEqual(again.predict(5)["p_positive"], self.m.predict(5)["p_positive"])

    def test_published_model_file_opens_and_keeps_both_versions(self):
        with open(model.MODEL_FILE, "rb") as f:
            saved = pickle.load(f)
        self.assertEqual(type(saved["listing"]).__module__, "ipo.model")
        p = model.predict_live(dict(gmp_pct=-5.0), saved)
        self.assertEqual(p["version"], model.VERSION)
        self.assertLess(p["p_positive"], p["old"]["p_positive"])
        self.assertIsNone(model.predict_live({}, saved)["gain_mid"])

    def test_ledger_entry_has_both_versions_and_demand(self):
        ipo = dict(slug="x", name="Example", status="Open", listing="2026-12-20", sme=False, gmp_pct=-5.0)
        verdict = dict(label="Avoid", score=20, flags=[])
        with open(model.MODEL_FILE, "rb") as f:
            p = model.predict_live(dict(gmp_pct=-5.0), pickle.load(f))
        rec = ledger.record(dict(ipo=ipo, scores=dict(listing=verdict, long_term=verdict), prediction=p,
                                 subscription=dict(qib=2.5, total=1.1, anchors=[("A", 1)])), at("08:00"))
        self.assertEqual(rec["demand"], dict(qib=2.5, nii=None, retail=None, employee=None, total=1.1))
        self.assertEqual((rec["model"]["version"], rec["model"]["call"], rec["model_old"]["call"]), (2, "down", "down"))
        json.dumps(rec)  # must be storable

    def test_versions_are_compared_only_where_both_were_logged(self):
        new = dict(gain_mid=-5, gain_low=-14, gain_high=0, p_positive=0.0, call="down")
        old = dict(new, p_positive=0.5)
        rows = [dict(state="scored", actual=-4, model=new, model_old=old), dict(state="scored", actual=9, model=new),
                dict(state="waiting for listing", model=new, model_old=old)]
        v = ledger.compare_versions(rows)
        self.assertEqual((v["n"], v["new"]["brier"], v["old"]["brier"], v["new"]["calls"]), (1, 0.0, 0.25, 100))
        self.assertEqual(ledger.compare_versions([]), dict(n=0))


if __name__ == "__main__":
    unittest.main()


class KeptResultsTests(unittest.TestCase):
    def test_result_survives_after_ipo_leaves_live_list(self):
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "outcomes.json")
        self.assertEqual(ledger.keep_results({"hgs-india-ipo": 33.33}, path=path), {"hgs-india-ipo": 33.33})
        # next run: the live list no longer shows HGS
        self.assertEqual(ledger.keep_results({"tmc-ipo": 9.03}, path=path),
                         {"hgs-india-ipo": 33.33, "tmc-ipo": 9.03})

    def test_first_value_seen_wins(self):
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "outcomes.json")
        ledger.keep_results({"a-ipo": 5.0}, path=path)
        self.assertEqual(ledger.keep_results({"a-ipo": 7.0}, path=path)["a-ipo"], 5.0)


class EarlyAndMoveTests(unittest.TestCase):
    def test_early_until_two_days_before_listing(self):
        c = dict(status="Open", listing="18-Dec")
        self.assertTrue(render.is_early(c, date(2026, 12, 12)))
        self.assertFalse(render.is_early(c, date(2026, 12, 16)))
        self.assertEqual(render.days_to_listing(dict(status="Open", listing="4-Jan"), date(2026, 12, 30)), 5)
        self.assertFalse(render.is_early(dict(status="Listed", listing="2026-12-18"), date(2026, 12, 12)))
        self.assertFalse(render.is_early(dict(status="Upcoming", listing=None), date(2026, 12, 12)))

    def test_move_is_measured_from_last_different_price(self):
        trend = [dict(date="9-Dec", gmp_pct=22.83), dict(date="10-Dec", gmp_pct=31.5),
                 dict(date="11-Dec", gmp_pct=39.37), dict(date="12-Dec", gmp_pct=39.37)]
        self.assertIn("+7.9 pts since 10 Dec", render.gmp_move(dict(gmp_pct=39.37, gmp_trend=trend)))
        self.assertEqual(render.gmp_move(dict(gmp_pct=None, gmp_trend=trend)), "")
        trend[-1]["gmp_pct"] = 37.8    # source changed today's price between reading the list and the trend page
        self.assertIn("+7.9 pts since 10 Dec", render.gmp_move(dict(gmp_pct=39.37, gmp_trend=trend)))


class NoGreyMarketPriceTests(unittest.TestCase):
    """Meta Tech, Dec 2026: rated Good on valuation and public mood alone, with no grey market price."""

    def listing(self, gmp):
        from ipo import scoring
        m = dict(gmp_pct=gmp, pe=10.0, peer_pe=30.0, status="Upcoming")
        with patch.object(scoring, "metrics", return_value=m):
            return scoring.evaluate({})["listing"]

    def test_no_price_means_no_rating(self):
        v = self.listing(None)
        self.assertEqual(v["label"], "Not enough data")
        self.assertIsNone(v["score"])

    def test_price_brings_the_rating_back_even_at_zero(self):
        self.assertIn(self.listing(30.0)["label"], ("Good", "Moderate"))
        self.assertNotEqual(self.listing(0.0)["label"], "Not enough data")


class LiveReportTests(unittest.TestCase):
    """17 Dec 2026: investorgain hid its GMP column; the premium now comes from the page's row data."""

    @staticmethod
    def page(row):
        payload = json.dumps({"initialTableResponse": {"msg": 1, "reportTableData": [row]}})
        return f'<script>self.__next_f.push([1,{json.dumps(payload)}])</script>'

    def row(self, **kw):
        r = {"~max_gmp1": "65", "~gmp_percent_calc": "38.98", "Price (₹)": "127", "Sub": "132.64x",
             "IPO Size": "&#8377;1,329.36 Cr", "Lot": "118", "Open": "11-Dec", "Close": "15-Dec", "BoA Dt": "16-Dec",
             "Listing": "18-Dec", "Updated-On": "<small><b>18-Dec 9:37</b></small>",
             "Name": '<a href="/gmp/atomberg-technologies-ipo/2101/" title="Atomberg Technologies">Atomberg</a>'
                     '<span class="badge">IPO</span><span class="badge">C</span>'}
        r.update(kw)
        return r

    def read(self, **kw):
        from ipo import market
        with patch.object(market, "get", return_value=self.page(self.row(**kw))), \
                patch.object(market, "_fill_saved"):
            return market.list_ipos(include_sme=True)[0]

    def test_current_premium_not_the_peak(self):
        r = self.read()
        self.assertEqual((r["gmp"], r["gmp_pct"], r["price"], r["subscription"]), (49.5, 38.98, 127.0, 132.64))
        self.assertEqual((r["open"], r["listing"], r["status"], r["size_cr"]), ("11-Dec", "18-Dec", "Closed", 1329.36))

    def test_never_quoted_or_no_price_is_no_gmp(self):
        self.assertIsNone(self.read(**{"~max_gmp1": "0", "~gmp_percent_calc": "0.00"})["gmp_pct"])
        self.assertIsNone(self.read(**{"Price (₹)": "0", "~gmp_percent_calc": "0.00"})["gmp_pct"])
        self.assertEqual(self.read(**{"~gmp_percent_calc": "0.00"})["gmp_pct"], 0.0)   # was quoted, fell to zero

    def test_listing_result(self):
        name = self.row()["Name"] + "<span><small><b>L@166.00 (30.71%)</b></small></span>"
        r = self.read(Name=name)
        self.assertEqual((r["status"], r["listing_price"], r["listing_gain_pct"]), ("Listed", 166.0, 30.71))

    def test_layout_change_fails_loudly(self):
        from ipo import market
        with patch.object(market, "get", return_value="<html></html>"), self.assertRaises(ValueError):
            market.list_ipos()

    def test_history_rebuilt_from_own_log(self):
        from ipo import pipeline
        rows = [dict(slug="a", logged_at="2026-12-15T08:00:00+05:30", gmp_pct=20.0),
                dict(slug="a", logged_at="2026-12-15T20:00:00+05:30", gmp_pct=22.0),
                dict(slug="a", logged_at="2026-12-17T20:00:00+05:30", gmp_pct=None),
                dict(slug="b", logged_at="2026-12-16T08:00:00+05:30", gmp_pct=5.0)]
        h = pipeline.gmp_history(dict(slug="a", gmp_pct=None), rows)
        self.assertEqual(h, [dict(date="15-Dec", gmp=None, gmp_pct=22.0)])


IPP_PAGE = """<table><tr><th>Company Name</th><th>Type</th><th>Unlisted Price (&#8377;)</th><th>Open</th><th>Close</th>
<th>Price Band (&#8377;)</th><th>Listing Date</th></tr>
<tr><td>Atomberg Technologies Ltd (MAINBOARD)</td><td>EQ</td><td>176.5</td><td>Dec 11, 2026</td><td>Dec 15, 2026</td>
<td>120&ndash;127</td><td>Dec 18, 2026</td></tr>
<tr><td>Quiet Co Ltd (BSE SME)</td><td>SME</td><td>50</td><td>Dec 11, 2026</td><td>Dec 15, 2026</td>
<td>48&ndash;50</td><td>Dec 18, 2026</td></tr></table>"""


class BackupSourceTests(unittest.TestCase):
    """If the main source stops giving a GMP, the site falls back to ipopremium.in, then to our own log."""

    def live(self, ipp=IPP_PAGE, entries=(), main_works=True):
        from ipo import market
        main = LiveReportTests.page(LiveReportTests().row(**{"~max_gmp1": "0", "~gmp_percent_calc": "0.00"}))

        def get(url, **kw):
            if "ipopremium" in url:
                return ipp
            if not main_works:
                raise ConnectionError("down")
            return main

        now = datetime.fromisoformat("2026-12-14T12:00:00+05:30")
        with patch.object(market, "get", side_effect=get), \
                patch("ipo.ledger.entries", return_value=list(entries)), \
                patch("ipo.market._status_from_dates", return_value="Closed"), \
                patch("ipo.market.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            clock.strptime.side_effect = datetime.strptime
            return market.list_ipos(include_sme=True)

    def test_main_source_without_gmp_uses_backup(self):
        r = self.live()[0]
        self.assertEqual((r["gmp"], r["gmp_pct"], r["gmp_source"]), (49.5, 38.98, "ipopremium"))

    def test_unchanged_price_counts_as_not_quoted(self):
        from ipo import market
        with patch.object(market, "get", return_value=IPP_PAGE):
            quiet = [b for b in market.backup_gmp() if b["sme"]][0]
        self.assertEqual((quiet["name"], quiet["price"], quiet["gmp_pct"]), ("Quiet Co", 50.0, None))

    def test_main_source_down_builds_list_from_backup(self):
        rows = self.live(main_works=False)
        self.assertEqual([r["slug"] for r in rows], ["atomberg-technologies-ipo", "quiet-co-ipo"])
        self.assertEqual((rows[0]["price"], rows[0]["listing"], rows[0]["gmp_source"]), (127.0, "18-Dec", "ipopremium"))

    def test_both_down_uses_recent_saved_price_with_its_date(self):
        log = [dict(slug="atomberg-technologies-ipo", logged_at="2026-12-12T08:00:00+05:30", gmp_pct=47.24)]
        r = self.live(ipp="<html></html>", entries=log)[0]
        self.assertEqual((r["gmp_pct"], r["gmp_source"], r["gmp_asof"]), (47.24, "saved", "12-Dec"))
        self.assertIn("last seen 12 Dec", render.gmp_move(r))

    def test_saved_price_too_old_is_not_used(self):
        log = [dict(slug="atomberg-technologies-ipo", logged_at="2026-12-08T08:00:00+05:30", gmp_pct=20.0)]
        self.assertIsNone(self.live(ipp="<html></html>", entries=log)[0]["gmp_pct"])


class OutageTests(unittest.TestCase):
    """Atomberg, 18 Dec 2026: misread entries from the outage outranked its real call made before listing."""

    def test_outage_entries_are_not_scored(self):
        good = dict(kind="prediction", slug="a", name="A", logged_at="2026-12-17T08:48:00+05:30",
                    listing_day="2026-12-18", gmp_pct=38.58, listing=dict(label="Moderate", score=60),
                    model=dict(gain_mid=38.58, gain_low=12, gain_high=59, p_positive=0.97, call="up"))
        bad = dict(good, logged_at="2026-12-18T07:52:00+05:30", listing_day=None, gmp_pct=None,
                   listing=dict(label="Not enough data", score=None),
                   model=dict(gain_mid=None, gain_low=None, gain_high=None, p_positive=None, call=None))
        row = ledger.scored([good, bad], {"a": 30.71})[0]
        self.assertEqual((row["logged_at"], row["direction_ok"], row["inside"]), (good["logged_at"], True, True))
        after = dict(bad, logged_at="2026-12-19T13:00:00+05:30")
        self.assertEqual(ledger.scored([good, after], {"a": 30.71})[0]["logged_at"], after["logged_at"])


class UnreadableListTests(unittest.TestCase):
    """29 Dec 2026: IPO links changed from /gmp/ to /ipo/, every row was skipped and the site showed 0 live IPOs."""

    def test_link_prefix_can_change(self):
        t = LiveReportTests()
        for prefix in ("/gmp/", "/ipo/", "/anything/"):
            r = t.read(Name=t.row()["Name"].replace("/gmp/", prefix))
            self.assertEqual((r["slug"], r["ig_id"], r["gmp_pct"]), ("atomberg-technologies-ipo", "2101", 38.98))

    def test_no_readable_row_is_an_error_not_an_empty_list(self):
        from ipo import market
        page = LiveReportTests.page(LiveReportTests().row(Name="Atomberg"))
        with patch.object(market, "get", return_value=page), self.assertRaises(ValueError):
            market.list_ipos(include_sme=True)

    def test_backup_without_price_column_still_gives_the_list(self):
        import re
        from ipo import market
        page = re.sub(r"<th>Unlisted.*?</th>", "", IPP_PAGE).replace("<td>176.5</td>", "").replace("<td>50</td>", "")
        with patch.object(market, "get", return_value=page):
            b = market.backup_gmp()[0]
        self.assertEqual((b["price"], b["gmp_pct"], b["listing"]), (127.0, None, "18-Dec"))

    def test_empty_snapshot_is_never_saved(self):
        from web import snapshot
        with patch.object(snapshot.pipeline, "all_ipos", return_value=[]), \
                patch("builtins.open") as opened, self.assertRaises(RuntimeError):
            snapshot.build(progress=lambda _: None)
        opened.assert_not_called()

    def test_dates_across_new_year(self):
        from ipo import market
        row = dict(open="28-Dec", close="30-Dec", listing="4-Jan")
        for day, want in ((date(2026, 12, 29), "Open"), (date(2026, 12, 31), "Allotted"),
                          (date(2027, 1, 2), "Allotted"), (date(2027, 1, 5), "Listed")):
            self.assertEqual(market._status_from_dates(row, day), want)
