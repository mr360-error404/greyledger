"""Listing results missing from the main source are filled from the backup, without touching known ones."""
import json
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from ipo import ledger, market

TODAY = date(2026, 12, 28)
LINK = '<a title="{0}" href="/news-detail/ipo/post-listed-ipo/{1}/33361/"><span>{0}</span></a>'
PAGE = (LINK.format("Other IPO Listing Day Recap: Opened at ₹500.00, Closed at ₹510.00", "other-ipo")
        + LINK.format("Sobo IPO Listing Day Recap: Opened at ₹1,079.50, Closed at ₹80.00", "sobo-ipo"))


def entry(slug, listing_day="2026-12-16", sme=True, price=81.0):
    return dict(kind="prediction", slug=slug, name=slug, sme=sme, price=price, listing_day=listing_day,
                logged_at="2026-12-10T08:00:00+05:30", listing=dict(label="Avoid", score=28),
                model=dict(gain_mid=1.2, gain_low=-9.0, gain_high=13.0, p_positive=0.45, call="flat"))


class BackupResultTests(unittest.TestCase):
    def test_reads_only_this_ipos_recap(self):
        self.assertEqual(market.recap_open(PAGE, "sobo-ipo"), 1079.5)
        self.assertIsNone(market.recap_open(PAGE, "third-ipo"))
        self.assertIsNone(market.recap_open(LINK.format("Sobo Shares Go Live", "sobo-ipo"), "sobo-ipo"))

    def test_gain_from_issue_price(self):
        page = LINK.format("Sobo IPO Listing Day Recap: Opened at ₹79.00, Closed at ₹79.00", "sobo-ipo")
        with patch.object(market, "get", return_value=page):
            self.assertEqual(market.backup_listing_gain("sobo-ipo", 81.0), -2.47)
            self.assertIsNone(market.backup_listing_gain("sobo-ipo", None))

    def test_only_overdue_sme_without_a_result_is_looked_up(self):
        rows = [entry("late-ipo"), entry("known-ipo"), entry("today-ipo", "2026-12-28"),
                entry("undated-ipo", None), entry("main-ipo", sme=False)]
        with patch.object(market, "backup_listing_gain", return_value=-2.47) as look:
            self.assertEqual(ledger.backup_results({"known-ipo": 5.0}, rows, TODAY), {"late-ipo": -2.47})
        look.assert_called_once_with("late-ipo", 81.0)

    def test_backup_failure_is_not_fatal(self):
        with patch.object(market, "backup_listing_gain", side_effect=OSError("down")):
            self.assertEqual(ledger.backup_results({}, [entry("late-ipo")], TODAY), {})

    def test_source_is_saved_and_first_value_wins(self):
        path = os.path.join(tempfile.mkdtemp(), "outcomes.json")
        ledger.keep_results({"a-ipo": 5.0}, path=path)
        ledger.keep_results({"a-ipo": 9.0, "sobo-ipo": -2.47}, path=path, source="chittorgarh")
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["a-ipo"]["gain"], 5.0)
        self.assertNotIn("source", saved["a-ipo"])
        self.assertEqual((saved["sobo-ipo"]["gain"], saved["sobo-ipo"]["source"]), (-2.47, "chittorgarh"))


if __name__ == "__main__":
    unittest.main()
