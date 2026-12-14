import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SCRIPTS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))

import fetch_news  # noqa: E402


class NewsSourceTests(unittest.TestCase):
    def test_atom_keeps_every_entry_and_uses_article_links(self):
        # Publisher feeds can put both a self link and the reader's link on each entry.
        xml = b"""
            <feed xmlns="http://www.w3.org/2005/Atom">
              <entry>
                <title>First release</title>
                <link rel="self" href="https://example.com/feed/first" />
                <link rel="alternate" href="https://example.com/news/first" />
                <published>2026-12-10T12:30:00Z</published>
              </entry>
              <entry>
                <title>Second release</title>
                <link href="https://example.com/news/second" />
                <published>2026-12-09T13:30:00Z</published>
              </entry>
            </feed>
        """
        with patch.object(fetch_news, "http_get", return_value=SimpleNamespace(content=xml)):
            items = fetch_news.parse_rss_feed("https://example.com/atom", "Example")

        self.assertEqual(
            [item["url"] for item in items],
            ["https://example.com/news/first", "https://example.com/news/second"],
        )

    def test_product_release_categories_control_the_feed(self):
        xml = b"""
            <rss version="2.0"><channel>
              <item>
                <title>Copilot release</title><link>https://example.com/copilot</link>
                <category>Copilot</category><category>Release</category>
              </item>
              <item>
                <title>Other release</title><link>https://example.com/other</link>
                <category>Release</category>
              </item>
              <item>
                <title>Copilot improvement</title><link>https://example.com/fix</link>
                <category>Copilot</category><category>Improvement</category>
              </item>
            </channel></rss>
        """
        config = {
            "name": "Example",
            "url": "https://example.com/changelog",
            "rss_url": "https://example.com/rss",
            "rss_required_categories": ["Copilot", "Release"],
        }
        with patch.object(fetch_news, "http_get", return_value=SimpleNamespace(content=xml)) as get:
            items = fetch_news.fetch_rss_source(config)
            # An empty matching set must not trigger a broad HTML crawl.
            config["rss_title_pattern"] = "Agent SDK"
            self.assertEqual(fetch_news.fetch_rss_source(config), [])

        self.assertEqual([item["title"] for item in items], ["Copilot release"])
        self.assertEqual([call.args for call in get.call_args_list], [(config["rss_url"],)] * 2)

    def test_only_dated_same_host_cards_are_collected(self):
        html = b"""
            <main>
              <div class="story"><h2>Release</h2><span>2026.12.10</span>
                <a href="/release?tracking=home">Read more</a></div>
              <div class="story"><h2>Navigation</h2><span>More</span>
                <a href="/pricing">Pricing</a></div>
              <div class="story"><h2>External</h2><span>2026.12.10</span>
                <a href="//other.example.com/other">Other page</a></div>
            </main>
        """
        config = {
            "name": "Example",
            "url": "https://example.com/news",
            "scrape_config": {
                "card_selector": "main .story",
                "link_selector": "a",
                "title_selector": "h2",
                "date_selector": "span",
            },
        }
        with patch.object(fetch_news, "http_get", return_value=SimpleNamespace(content=html)):
            items = fetch_news.fetch_scrape_source(config)

        self.assertEqual(
            [(item["title"], item["date"], item["url"]) for item in items],
            [("Release", "2026-12-10", "https://example.com/release")],
        )

    def test_article_date_discovered_after_fetch_must_fit_the_edition(self):
        # The source index does not provide dates. An old article would look new
        # if the scraper only applied the window before visiting its URL.
        old_article = {
            "title": "Older release",
            "url": "https://example.com/old",
            "date": "",
            "summary": "",
            "source": "Example",
        }
        html = b'<meta property="article:published_time" content="2025-12-10">'
        response = SimpleNamespace(content=html, raise_for_status=lambda: None)
        config = {"sources": [{"name": "Example", "label": "Example", "fetch_method": "scrape"}]}
        with tempfile.TemporaryDirectory() as dirname:
            archive = Path(dirname)
            with (
                patch.object(sys, "argv", ["fetch_news.py", "--date", "2026-12-10"]),
                patch.object(fetch_news, "ARCHIVE_DIR", archive),
                patch.object(fetch_news, "load_seen_urls", return_value=set()),
                patch.object(fetch_news, "load_sources", return_value=config),
                patch.object(fetch_news, "fetch_scrape_source", return_value=[old_article]),
                patch.object(fetch_news, "fetch_public_x_posts", return_value=[]),
                patch.object(fetch_news.requests, "get", return_value=response),
                patch.object(fetch_news, "write_archive_json") as write,
            ):
                fetch_news.main()
                write.assert_not_called()
        self.assertEqual(old_article["date"], "2025-12-10")


if __name__ == "__main__":
    unittest.main()
