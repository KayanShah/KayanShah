import importlib.util
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "refresh_images", Path(__file__).with_name("refresh-images.py"))
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)


def card(count):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="340" height="200">'
            f'<text>Total Contributions</text><text>{count}</text></svg>').encode()


class RefreshTests(unittest.TestCase):
    def test_activity_graph_preserves_two_points_with_the_same_day_number(self):
        start = date(2026, 11, 27)
        days = [(start + timedelta(days=offset)).day for offset in range(31)]
        labels = "".join(f'<text class="ct-horizontal">{day}</text>' for day in days)
        points = "".join(f'<line class="ct-point" ct:value="{i}"/>' for i in range(len(days)))
        original = (f'<svg xmlns="http://www.w3.org/2000/svg" '
                    f'xmlns:ct="http://gionkunz.github.com/chartist-js/ct" width="1200" height="420">'
                    f'<title>Contribution Graph</title>{labels}{points}</svg>').encode()
        root = refresh.svg_root(original, "Contribution Graph")
        annotated = refresh.date_graph(original, root, date(2026, 12, 28))
        stored = refresh.svg_root(annotated, "Contribution Graph")
        _, counts = refresh.metrics(stored, "graph")
        self.assertEqual(len(counts), 31)
        self.assertEqual(counts["2026-11-27"], 0)
        self.assertEqual(counts["2026-12-27"], 30)

    def test_small_changes_accumulate_against_last_saved_count(self):
        with TemporaryDirectory() as directory, patch.object(refresh, "ASSETS", Path(directory)):
            path = Path(directory) / "stats.svg"
            path.write_bytes(card("1,234"))
            source = {"expected": "Total Contributions", "mode": "streak"}
            with patch.object(refresh, "fetch", return_value=card("1,239")):
                self.assertEqual(refresh.refresh_one("stats", source, None, False, 10), (False, True))
                self.assertEqual(path.read_bytes(), card("1,234"))
            with patch.object(refresh, "fetch", return_value=card("1,244")):
                self.assertEqual(refresh.refresh_one("stats", source, None, False, 10), (True, True))
                self.assertEqual(path.read_bytes(), card("1,244"))

    def test_forced_refresh_accepts_small_change_but_not_an_error_card(self):
        with TemporaryDirectory() as directory, patch.object(refresh, "ASSETS", Path(directory)):
            path = Path(directory) / "stats.svg"
            path.write_bytes(card(100))
            source = {"expected": "Total Contributions", "mode": "streak"}
            with patch.object(refresh, "fetch", return_value=card(101)):
                self.assertEqual(refresh.refresh_one("stats", source, None, True, 10), (True, True))
            with patch.object(refresh, "fetch", return_value=card("ERROR!!!")):
                with self.assertRaises(ValueError):
                    refresh.refresh_one("stats", source, None, True, 10)
            self.assertEqual(path.read_bytes(), card(101))

    def test_fourth_hour_records_refresh_even_with_no_image_changes(self):
        with TemporaryDirectory() as directory, patch.object(refresh, "ASSETS", Path(directory)):
            stamp = Path(directory) / ".last-refresh"
            last = datetime(2026, 12, 27, 0, 12, tzinfo=timezone.utc)
            stamp.write_text(last.isoformat() + "\n")
            (Path(directory) / "stats.svg").write_bytes(card(100))
            sources = Path(directory) / "sources.json"
            sources.write_text('{"stats": {"expected": "Total Contributions", "mode": "streak"}}')
            with patch.object(refresh, "SOURCES", sources), patch.object(refresh, "datetime") as clock, \
                    patch.object(refresh, "fetch", return_value=card(100)), patch("sys.argv", ["refresh-images"]):
                clock.fromisoformat = datetime.fromisoformat
                clock.now.return_value = last.replace(hour=3, minute=0)
                self.assertEqual(refresh.main(), 0)
                self.assertEqual(stamp.read_text().strip(), last.isoformat())
                clock.now.return_value = last.replace(hour=4, minute=0)
                self.assertEqual(refresh.main(), 0)
                self.assertEqual(stamp.read_text().strip(), clock.now.return_value.isoformat())
