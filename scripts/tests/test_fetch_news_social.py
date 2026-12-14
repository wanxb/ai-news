import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch


SCRIPTS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))

from fetch_news import enrich_articles, filter_by_window, generate_edition  # noqa: E402


def social_article(**overrides):
    article = {
        "title": "Public X post",
        "url": "https://x.com/OpenAI/status/1234567890123456789",
        "date": "2026-07-29",
        "source": "OpenAI",
        "summary": "",
        "source_type": "social",
        "platform": "X",
        "account": "@OpenAI",
        "external_id": "1234567890123456789",
    }
    article.update(overrides)
    return article


class SocialPipelineTests(unittest.TestCase):
    def test_social_posts_skip_page_enrichment(self):
        article = social_article()

        with patch("fetch_news.requests.get") as request_get:
            enriched = enrich_articles([article])

        request_get.assert_not_called()
        self.assertEqual(enriched, [article])

    def test_filter_deduplicates_posts_within_current_run(self):
        article = social_article()

        filtered = filter_by_window(
            [article, dict(article)],
            date(2026, 7, 28),
            date(2026, 7, 29),
            set(),
        )

        self.assertEqual(filtered, [article])

    def test_edition_keeps_social_metadata_as_plain_text(self):
        article = social_article(title="New <model> & safety update")
        config = {
            "sources": [{
                "id": "openai",
                "name": "OpenAI",
                "label": "OpenAI",
                "badge_color": "#10a37f",
                "enabled": True,
            }],
            "display_order": ["openai"],
        }

        edition = generate_edition(date(2026, 7, 29), [article], config)
        item = edition["items"][0]

        # The reader inserts this text with textContent rather than treating it as HTML.
        self.assertEqual(item["title"], "New <model> & safety update")
        self.assertEqual(item["date"], "2026-07-29")
        self.assertEqual(item["source"], "OpenAI")
        self.assertEqual(item["platform"], "X")
        self.assertEqual(item["account"], "@OpenAI")


if __name__ == "__main__":
    unittest.main()
