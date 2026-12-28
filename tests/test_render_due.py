"""An IPO whose listing day passed without a result must not be shown as the next result."""
import unittest
from datetime import date

from web import render

TODAY = date(2026, 12, 28)


def row(name, listing_day, actual=None):
    return {"slug": name.lower(), "name": name, "listing_day": listing_day, "actual": actual,
            "listing": {"label": "Avoid", "score": 28}, "long_term": {"label": "Avoid", "score": 38},
            "model": {"gain_mid": 1.2, "gain_low": -9.0, "gain_high": 13.0, "p_positive": 0.45, "call": "flat"}}


class DueTests(unittest.TestCase):
    def test_overdue_only_after_listing_day_without_result(self):
        self.assertTrue(render.is_overdue(row("Old", "2026-12-16"), TODAY))
        self.assertFalse(render.is_overdue(row("Today", "2026-12-28"), TODAY))
        self.assertFalse(render.is_overdue(row("Next", "2026-12-31"), TODAY))
        self.assertFalse(render.is_overdue(row("Undated", None), TODAY))
        self.assertFalse(render.is_overdue(row("Done", "2026-12-16", 5.0), TODAY))

    def test_home_page_skips_overdue(self):
        rows = [row("Oldco", "2026-12-16"), row("Nextco", "2026-12-31")]
        board = render.scoreboard(rows, {}, 2, TODAY)
        self.assertIn("Next result: <b>Nextco</b>, 31 Dec", board)
        self.assertNotIn("Oldco", board)
        self.assertNotIn("Oldco", render.record_strip(rows, {}, TODAY))

    def test_only_overdue_left(self):
        self.assertIn("No listing due yet", render.scoreboard([row("Oldco", "2026-12-16")], {}, 1, TODAY))


if __name__ == "__main__":
    unittest.main()
