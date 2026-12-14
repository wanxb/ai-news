import gzip
import json
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from github_ranking import count_periods, read_events  # noqa: E402


class GitHubRankingTests(unittest.TestCase):
    def test_only_started_watch_events_count(self):
        event = {
            "type": "WatchEvent",
            "payload": {"action": "started"},
            "created_at": "2026-12-10T08:00:00Z",
            "repo": {"id": 11},
            "actor": {"id": 21},
        }
        lines = [event, dict(event, type="ForkEvent"), dict(event, payload={"action": "removed"})]
        raw = gzip.compress("\n".join(map(json.dumps, lines)).encode())
        self.assertEqual(list(read_events(raw)), [["2026-12-10T08:00:00Z", 11, 21]])

    def test_beijing_midnight_and_cross_day_deduplication(self):
        # Midnight in Beijing is 16:00 UTC on the preceding day.
        events = [
            ["2026-11-10T15:59:59Z", 11, 6],
            ["2026-11-10T16:00:00Z", 11, 5],
            ["2026-12-03T16:00:00Z", 11, 1],
            ["2026-12-09T15:59:59Z", 11, 2],
            ["2026-12-09T16:00:00Z", 11, 1],
            ["2026-12-10T15:59:59Z", 11, 3],
            ["2026-12-10T16:00:00Z", 11, 4],
            ["2026-12-10T00:00:00Z", 9, 3],
        ]
        result = count_periods(events, date(2026, 12, 10))
        self.assertEqual(result, {"day": [(11, 2), (9, 1)], "week": [(11, 3), (9, 1)], "month": [(11, 4), (9, 1)]})


if __name__ == "__main__":
    unittest.main()
