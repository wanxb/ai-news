#!/usr/bin/env python3
"""
AI News Aggregator — daily news scraper for the shared archive reader.

Fetches the latest AI news from Anthropic, OpenAI, Google AI, and DeepMind,
writes Archive/YYYY-MM-DD.json, deduplicates via .seen-urls.txt,
and refreshes the index of daily reports.

Usage:
    python scripts/fetch_news.py                     # run for today in Beijing
    python scripts/fetch_news.py --date 2026-07-01   # run for a specific date
    python scripts/fetch_news.py --dry-run            # preview without writing
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, date
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from social_sources import fetch_public_x_posts

# ── Paths ──────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent
ARCHIVE_DIR = BASE_DIR / "Archive"
ARCHIVE_INDEX = ARCHIVE_DIR / "index.json"
SEEN_URLS_FILE = ARCHIVE_DIR / ".seen-urls.txt"
SOURCES_FILE = BASE_DIR / "scripts" / "sources.json"

# Ensure Archive/ exists
ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
SEEN_URLS_FILE.parent.mkdir(parents=True, exist_ok=True)

# ── Source Config ───────────────────────────────────────────────────────────

def load_sources() -> dict:
    """Load and return the sources.json config."""
    if not SOURCES_FILE.exists():
        log(f"  ✗ sources.json not found at {SOURCES_FILE}")
        sys.exit(1)
    try:
        cfg = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
        return cfg
    except json.JSONDecodeError as e:
        log(f"  ✗ Invalid sources.json: {e}")
        sys.exit(1)


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}
TIMEOUT = 30  # seconds
BEIJING_TZ = ZoneInfo("Asia/Shanghai")

Article = Dict[str, str]  # Required: title, url, date, source, summary


# ── Helpers ─────────────────────────────────────────────────────────────────

def log(msg: str) -> None:
    print(f"[{datetime.now(BEIJING_TZ):%H:%M:%S}] {msg}", file=sys.stderr)


def http_get(url: str) -> Optional[requests.Response]:
    """Safe HTTP GET — returns None on failure."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        return resp
    except requests.RequestException as e:
        log(f"  ✗ HTTP error fetching {url}: {e}")
        return None


def parse_date(date_str: str) -> Optional[date]:
    """Try to parse a date string in various formats."""
    fmts = [
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%Y.%m.%d",  # Seed uses dots on its publication cards.
        "%d %b %Y",
        "%d %B %Y",
        "%B %d, %Y",
        "%b %d, %Y",
        "%a, %d %b %Y %H:%M:%S %z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%SZ",
    ]
    for fmt in fmts:
        try:
            dt = datetime.strptime(date_str.strip(), fmt)
            if dt.tzinfo is not None:
                dt = dt.astimezone(BEIJING_TZ)
            return dt.date()
        except ValueError:
            continue
    # Fallback: email.utils for RFC 2822 dates (common in RSS)
    try:
        dt = parsedate_to_datetime(date_str.strip())
        if dt.tzinfo is not None:
            dt = dt.astimezone(BEIJING_TZ)
        return dt.date()
    except (ValueError, TypeError):
        pass
    return None


def date_range_for(today: date) -> Tuple[date, date]:
    """
    Determine coverage window.

    Runs daily at 07:00 China time, covering the previous calendar day.
    - Monday: covers Sat+Sun+Mon (weekend catch-up since Fri 23:00 UTC run
      covers Sat morning, but Sat/Sun runs cover the full weekend)
    - All other days: covers yesterday → today (1 day window)
    """
    wd = today.weekday()  # Mon=0, Sun=6
    if wd == 0:  # Monday — catch up any Friday/Saturday items missed by weekend runs
        start = today - timedelta(days=3)
    elif wd == 6:  # Sunday — catch up Saturday too
        start = today - timedelta(days=2)
    else:
        start = today - timedelta(days=1)
    return start, today


# ── Dedup ───────────────────────────────────────────────────────────────────

def load_seen_urls() -> set:
    """Load previously seen URLs from .seen-urls.txt."""
    if SEEN_URLS_FILE.exists():
        raw = SEEN_URLS_FILE.read_text(encoding="utf-8").strip()
        return {line.strip() for line in raw.splitlines() if line.strip()}
    return set()


def save_seen_urls(urls: set) -> None:
    """Write dedup record (sorted)."""
    SEEN_URLS_FILE.write_text(
        "\n".join(sorted(urls)) + "\n",
        encoding="utf-8",
    )
    log(f"  ✓ Updated dedup file ({len(urls)} total URLs)")


# ── Feed Parsers ────────────────────────────────────────────────────────────

def parse_rss_feed(
    url: str, source_name: str, required_categories: frozenset[str] = frozenset(),
) -> List[Article]:
    """Parse an RSS or Atom feed into articles.

    Handles both RSS 2.0 (<item>) and Atom (<entry>) formats.
    """
    log(f"  → Fetching RSS feed: {url}")
    resp = http_get(url)
    if resp is None:
        return []

    articles: List[Article] = []
    try:
        root = ElementTree.fromstring(resp.content)
    except ElementTree.ParseError as e:
        log(f"  ✗ XML parse error: {e}")
        # Fall back to BeautifulSoup for malformed feeds
        soup = BeautifulSoup(resp.content, "lxml-xml")
        root = soup.find("rss") or soup.find("feed")
        if root is None:
            return []
        return _parse_feed_soup(root, source_name, required_categories)

    # Match all entries in namespaced feeds as well as plain RSS.
    items = root.findall(".//{*}item") or root.findall(".//{*}entry")
    for item in items:
        if required_categories:
            categories = {
                (tag.get("term") or tag.text or "").strip().casefold()
                for tag in item.findall("{*}category")
            }
            if not required_categories.issubset(categories):
                continue
        article = _parse_feed_item(item, source_name)
        if article:
            articles.append(article)

    return articles


def _parse_feed_soup(
    soup: BeautifulSoup, source_name: str, required_categories: frozenset[str],
) -> List[Article]:
    """Recover malformed feeds while retaining their configured category filters."""
    articles: List[Article] = []
    for item in soup.find_all("item") or soup.find_all("entry"):
        if required_categories:
            categories = {
                (tag.get("term") or tag.get_text()).strip().casefold()
                for tag in item.find_all("category", recursive=False)
            }
            if not required_categories.issubset(categories):
                continue
        title_tag = item.find("title")
        link_tag = item.find("link")
        date_tag = item.find("pubDate") or item.find("published") or item.find("updated")
        desc_tag = item.find("description") or item.find("summary")

        title = title_tag.text.strip() if title_tag else ""
        url = link_tag.text.strip() if link_tag and link_tag.text else ""
        if not url and link_tag and link_tag.get("href"):
            url = link_tag["href"].strip()
        pub_date = date_tag.text.strip() if date_tag else ""
        summary = ""
        if desc_tag:
            # Strip HTML tags from description
            summary = BeautifulSoup(desc_tag.text, "html.parser").get_text(separator=" ", strip=True)
            if len(summary) > 200:
                summary = summary[:200].rsplit(" ", 1)[0] + "…"

        if not title or not url:
            continue

        articles.append({
            "title": title,
            "url": url,
            "date": pub_date,
            "source": source_name,
            "summary": summary,
        })
    return articles


def _parse_feed_item(item, source_name: str) -> Optional[Article]:
    """Parse a single RSS item or Atom entry from ElementTree node."""
    def _tag(elem, name: str) -> Optional[str]:
        """Get text from a child tag, handling namespaces."""
        for child in elem.iter():
            t = child.tag.split("}")[-1] if "}" in child.tag else child.tag
            if t == name:
                return child.text.strip() if child.text else None
        return None

    title = _tag(item, "title")
    url = _tag(item, "link")
    pub_date = _tag(item, "pubDate") or _tag(item, "published") or _tag(item, "updated")
    desc = _tag(item, "description") or _tag(item, "summary")

    # Atom uses alternate links for the article and may link the feed itself too.
    if not url:
        for link in item.findall("{*}link"):
            href = link.get("href")
            if href and link.get("rel", "alternate") == "alternate":
                url = href.strip()
                break

    if not title or not url:
        return None

    # Some changelogs repeat the title or version as the description.
    if not desc or title.endswith(desc):
        desc = _tag(item, "encoded") or _tag(item, "content") or desc

    summary = ""
    if desc:
        soup = BeautifulSoup(desc, "html.parser")
        summary = soup.get_text(separator=" ", strip=True)
        if len(summary) > 200:
            summary = summary[:200].rsplit(" ", 1)[0] + "…"

    return {
        "title": title,
        "url": url,
        "date": pub_date or "",
        "source": source_name,
        "summary": summary,
    }


# ── Generic Fetchers ────────────────────────────────────────────────────────

def fetch_rss_source(cfg_entry: dict) -> List[Article]:
    """Generic RSS fetcher — handles single rss_url or multiple rss_urls.

    Reads 'rss_url' (str) or 'rss_urls' (list) from the config entry.
    Shared feeds can require categories or match titles; filtered sources skip the HTML fallback.
    """
    articles: List[Article] = []
    source_name = cfg_entry["name"]
    seen_urls: set = set()

    rss_urls = list(cfg_entry.get("rss_urls", []))
    if cfg_entry.get("rss_url"):
        rss_urls.append(cfg_entry["rss_url"])

    # Keep a shared changelog within the source's editorial scope.
    required_categories = frozenset(
        category.casefold() for category in cfg_entry.get("rss_required_categories", [])
    )
    title_pattern = cfg_entry.get("rss_title_pattern")
    for url in rss_urls:
        items = parse_rss_feed(url, source_name, required_categories)
        for art in items:
            if title_pattern and not re.search(title_pattern, art["title"], re.IGNORECASE):
                continue
            if art["url"] not in seen_urls:
                seen_urls.add(art["url"])
                articles.append(art)
        if items:
            log(f"  ✓ Found {len(items)} articles from {url}")

    if articles:
        log(f"  ✓ Total: {len(articles)} unique articles from {source_name}")
        return articles

    # An HTML fallback would bypass filters on a shared product feed.
    if required_categories or title_pattern:
        return []

    # Sources with editorial feeds can opt out of an unfiltered link crawl.
    fallback = cfg_entry.get("fallback_url", cfg_entry.get("url"))
    if fallback:
        log(f"  → RSS failed, scraping HTML: {fallback}")
        return _generic_scrape(fallback, source_name, cfg_entry.get("scrape_config", {}))

    return []


def fetch_scrape_source(cfg_entry: dict) -> List[Article]:
    """Generic HTML scrape fetcher."""
    return _generic_scrape(
        cfg_entry["url"],
        cfg_entry["name"],
        cfg_entry.get("scrape_config", {}),
    )


def _generic_scrape(url: str, source_name: str, scrape_config: dict) -> List[Article]:
    """Scrape a URL for article links.

    scrape_config can have:
      - link_pattern: str — only keep links whose href contains this string
      - base_url: str — prepend to relative links
      - selector: str — CSS selector override (default: looks for <a> tags)
      - card_selector: str — scopes collection to publication cards with dates
    """
    articles: List[Article] = []
    pattern = scrape_config.get("link_pattern")
    base = scrape_config.get("base_url", "")

    resp = http_get(url)
    if resp is None:
        return []

    soup = BeautifulSoup(resp.content, "lxml")
    if scrape_config.get("card_selector"):
        return _scrape_publication_cards(soup, url, source_name, scrape_config)

    links = soup.select(scrape_config.get("selector", "a"))

    seen_titles = set()
    for a_tag in links:
        href = a_tag.get("href", "")
        title = a_tag.get_text(strip=True)

        # Apply link pattern filter
        if pattern and pattern not in href:
            continue
        if not href or not title or len(title) < 5:
            continue

        # Skip navigation/social links
        if href.startswith("#") or href.startswith("javascript:"):
            continue

        if title in seen_titles:
            continue
        seen_titles.add(title)

        # Make absolute URL
        if href.startswith("/"):
            href = base + href if base else href
        elif not href.startswith("http"):
            href = base + "/" + href if base else href

        articles.append({
            "title": title,
            "url": href,
            "date": "",
            "source": source_name,
            "summary": "",
        })

    if articles:
        log(f"  ✓ Scraped {len(articles)} links from {url}")
    else:
        log(f"  ✗ No links found at {url} (may be JS-rendered)")

    return articles


def _scrape_publication_cards(
    soup: BeautifulSoup, listing_url: str, source_name: str, config: dict,
) -> List[Article]:
    """Read the date on each publication card before queuing article requests."""
    articles: List[Article] = []
    host = urlsplit(listing_url).netloc
    link_selector = config.get("link_selector")
    summary_selector = config.get("summary_selector")
    for card in soup.select(config["card_selector"]):
        link = card.select_one(link_selector) if link_selector else card
        heading = card.select_one(config["title_selector"])
        if link is None or not link.get("href") or heading is None:
            continue
        title = heading.get_text(" ", strip=True)
        if not title:
            continue
        # Keep follow-up requests on the publisher's host. These listings identify
        # articles by path and sometimes append analytics queries to the links.
        target = urlsplit(urljoin(listing_url, link["href"]))
        if target.scheme != "https" or target.netloc != host:
            continue
        published = None
        for node in card.select(config["date_selector"]):
            published = parse_date(node.get("datetime") or node.get_text(" ", strip=True))
            if published:
                break
        if published is None:
            continue
        summary = card.select_one(summary_selector) if summary_selector else None
        articles.append({
            "title": title,
            "url": target._replace(query="", fragment="").geturl(),
            "date": published.isoformat(),
            "source": source_name,
            "summary": summary.get_text(" ", strip=True) if summary else "",
        })
    log(f"  → Dated publications on listing: {len(articles)}")
    return articles


# ── Source Fetchers ─────────────────────────────────────────────────────────

def fetch_anthropic() -> List[Article]:
    """Fetch news from Anthropic.

    Anthropic has no working official RSS feed (feed.xml and rss.xml both
    return 404 / no response), so we scrape the /news page directly.
    """
    articles: List[Article] = []

    log("  → No official RSS — scraping HTML...")
    resp = http_get("https://www.anthropic.com/news")
    if resp is None:
        return []

    soup = BeautifulSoup(resp.content, "lxml")
    # Try common article card patterns
    for selector in [
        "article a[href*='/news/']",
        "[class*='card'] a[href*='/news/']",
        "a[href*='/news/']",
    ]:
        links = soup.select(selector)
        if links:
            break

    seen_titles = set()
    for a_tag in links:
        href = a_tag.get("href", "")
        if not href or "/news/" not in href:
            continue
        if href.startswith("/"):
            href = "https://www.anthropic.com" + href
        title = a_tag.get_text(strip=True)
        if not title or len(title) < 5 or title in seen_titles:
            continue
        seen_titles.add(title)
        articles.append({
            "title": title,
            "url": href,
            "date": "",
            "source": "Anthropic",
            "summary": "",
        })

    log(f"  ✓ Scraped {len(articles)} article links")
    return articles


def fetch_openai() -> List[Article]:
    """Fetch news from OpenAI.

    Confirmed working RSS: https://openai.com/news/rss.xml
    """
    articles = parse_rss_feed("https://openai.com/news/rss.xml", "OpenAI")
    if articles:
        log(f"  ✓ Found {len(articles)} articles from RSS")
        return articles

    # Fallback: scrape /news/ or /index/
    for page_url in ["https://openai.com/news/", "https://openai.com/index/"]:
        log(f"  → RSS failed, trying HTML scrape: {page_url}")
        resp = http_get(page_url)
        if resp is None:
            continue

        soup = BeautifulSoup(resp.content, "lxml")
        links = soup.select("a[href*='/index/']")
        if not links:
            links = soup.select("a[href*='/news/']")
        if not links:
            # Try any article-like link
            links = soup.select("article a, [class*='card'] a, [class*='post'] a")

        seen_titles = set()
        for a_tag in links:
            href = a_tag.get("href", "")
            if not href:
                continue
            # OpenAI uses relative paths starting with /index/...
            if href.startswith("/"):
                href = "https://openai.com" + href
            title = a_tag.get_text(strip=True)
            if not title or len(title) < 5 or title in seen_titles:
                continue
            seen_titles.add(title)
            articles.append({
                "title": title,
                "url": href,
                "date": "",
                "source": "OpenAI",
                "summary": "",
            })

        if articles:
            log(f"  ✓ Scraped {len(articles)} article links")
            break
        else:
            log("  ✗ No links found (may be JS-rendered)")

    return articles


def fetch_google_ai() -> List[Article]:
    """Fetch news from Google AI Blog.

    Confirmed working RSS feeds:
      - https://blog.google/technology/ai/rss/  (AI research & technology)
      - https://blog.google/innovation-and-ai/rss/  (broader AI products)
    """
    seen_urls: set = set()
    collected: List[Article] = []

    for feed_name, rss_url in [
        ("Gemini (Google AI tech)", "https://blog.google/technology/ai/rss/"),
        ("Gemini (Innovation & AI)", "https://blog.google/innovation-and-ai/rss/"),
    ]:
        articles = parse_rss_feed(rss_url, "Gemini")
        if articles:
            log(f"  ✓ Found {len(articles)} articles from {feed_name}")
            for art in articles:
                if art["url"] not in seen_urls:
                    seen_urls.add(art["url"])
                    collected.append(art)

    if collected:
        log(f"  ✓ Total: {len(collected)} unique articles across Google feeds")
        return collected

    # Fallback: scrape the main page
    log("  → RSS failed, scraping HTML...")
    resp = http_get("https://blog.google/technology/ai/")
    if resp is None:
        return []

    soup = BeautifulSoup(resp.content, "lxml")
    links = soup.select("a[href*='/technology/ai/']")
    seen_titles = set()
    for a_tag in links:
        href = a_tag.get("href", "")
        if not href:
            continue
        if href.startswith("/"):
            href = "https://blog.google" + href
        title = a_tag.get_text(strip=True)
        if not title or len(title) < 5 or title in seen_titles:
            continue
        seen_titles.add(title)
        articles.append({
            "title": title,
            "url": href,
            "date": "",
            "source": "Gemini",
            "summary": "",
        })

    log(f"  ✓ Scraped {len(articles)} article links")
    return articles


def fetch_deepmind() -> List[Article]:
    """Fetch news from DeepMind blog.

    Confirmed working RSS: https://deepmind.google/blog/rss.xml
    """
    articles = parse_rss_feed("https://deepmind.google/blog/rss.xml", "Gemini")
    if articles:
        log(f"  ✓ Found {len(articles)} articles from DeepMind RSS")
        return articles

    log("  → RSS failed, scraping HTML...")
    resp = http_get("https://deepmind.google/blog/")
    if resp is None:
        return []

    soup = BeautifulSoup(resp.content, "lxml")
    links = soup.select("a[href*='/blog/']")
    seen_titles = set()
    articles = []
    for a_tag in links:
        href = a_tag.get("href", "")
        if not href:
            continue
        if href.startswith("/"):
            href = "https://deepmind.google" + href
        title = a_tag.get_text(strip=True)
        if not title or len(title) < 5 or title in seen_titles:
            continue
        seen_titles.add(title)
        articles.append({
            "title": title,
            "url": href,
            "date": "",
            "source": "Gemini",
            "summary": "",
        })

    log(f"  ✓ Scraped {len(articles)} article links")
    return articles


# ── Article Filtering ───────────────────────────────────────────────────────

def enrich_articles(articles: List[Article]) -> List[Article]:
    """Try to fetch missing publication dates and summaries by visiting each URL."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def enrich_one(art: Article) -> Article:
        """Fetch metadata for one article. Returns art as-is on failure (skip silently)."""
        if art.get("source_type") == "social":
            return art
        if art["date"] and art["summary"]:
            return art  # Already has all info (e.g., from RSS)
        try:
            resp = requests.get(art["url"], headers=HEADERS, timeout=8)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.content, "lxml")

            # Try to extract date
            if not art["date"]:
                for meta in soup.select("meta[property='article:published_time'], meta[name='pubdate'], time"):
                    content = meta.get("content", "") or meta.get("datetime", "") or meta.text.strip()
                    if content:
                        parsed = parse_date(content)
                        if parsed:
                            # Keep the year so the window can be checked after enrichment.
                            art["date"] = parsed.isoformat()
                            break

            # Try to extract description/summary
            if not art["summary"]:
                for meta in soup.select("meta[name='description'], meta[property='og:description']"):
                    desc = meta.get("content", "")
                    if desc:
                        art["summary"] = desc[:200].rsplit(" ", 1)[0] + "…" if len(desc) > 200 else desc
                        break
                if not art["summary"]:
                    # Try first paragraph
                    p = soup.select_one("article p, main p, .content p, .post-content p")
                    if p:
                        text = p.get_text(strip=True)
                        art["summary"] = text[:200].rsplit(" ", 1)[0] + "…" if len(text) > 200 else text
        except requests.RequestException:
            pass
        except Exception:
            pass
        return art

    with ThreadPoolExecutor(max_workers=8) as pool:
        enriched = list(pool.map(enrich_one, articles))

    return enriched


def filter_by_window(
    articles: List[Article],
    start: date,
    end: date,
    seen_urls: set,
) -> List[Article]:
    """Filter articles by coverage window and dedup.

    Returns only new articles within the date window.
    """
    fresh: List[Article] = []
    current_urls: set = set()
    for art in articles:
        url = art["url"].rstrip("/")
        if url in seen_urls or url in current_urls:
            continue

        # Check date if available
        if art["date"]:
            parsed = parse_date(art["date"])
            if parsed and (parsed < start or parsed > end):
                continue

        current_urls.add(url)
        fresh.append(art)

    return fresh


# ── Report Generation ───────────────────────────────────────────────────────

def weekday_name(d: date) -> str:
    return ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][d.weekday()]


def archive_publication_date(issue: date, published: str) -> str:
    """Normalize source dates while keeping a dated edition usable when a date is missing."""
    parsed = parse_date(published)
    if parsed:
        return parsed.isoformat()
    if re.fullmatch(r"\d{2}-\d{2}", published):
        month, day = map(int, published.split("-"))
        # Early January reports can contain articles published in December.
        year = issue.year - (month - issue.month > 6)
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            pass
    return issue.isoformat()


def generate_edition(issue: date, articles: List[Article], sources_cfg: dict) -> dict:
    """Produce the data consumed by the same reader in both sites."""
    labels = {source["name"]: source["label"] for source in sources_cfg["sources"]}
    items = []
    for article in articles:
        item = {
            "title": article["title"],
            "url": article["url"],
            "source": labels.get(article["source"], article["source"]),
            "date": archive_publication_date(issue, article.get("date", "")),
            "summary": article.get("summary", ""),
        }
        for field in ("platform", "account"):
            if article.get(field):
                item[field] = article[field]
        items.append(item)
    items.sort(key=lambda item: item["date"], reverse=True)
    return {"date": issue.isoformat(), "items": items}


def write_archive_json(path: Path, data) -> None:
    """Replace a complete JSON file so a reader cannot see a partial write."""
    pending = path.with_suffix(".json.tmp")
    pending.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pending.replace(path)


def update_archive_index() -> int:
    dates = sorted(
        (entry.stem for entry in ARCHIVE_DIR.glob("*.json")
         if re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry.stem)),
        reverse=True,
    )
    write_archive_json(ARCHIVE_INDEX, dates)
    log(f"  ✓ Archive index refreshed ({len(dates)} editions)")
    return len(dates)


def update_seen_urls(seen: set, new_articles: List[Article]) -> None:
    """Add new article URLs to the dedup record."""
    for art in new_articles:
        seen.add(art["url"].rstrip("/"))
    save_seen_urls(seen)


def main():
    parser = argparse.ArgumentParser(
        description="AI News Aggregator — fetch, generate, and deploy daily news reports.",
    )
    parser.add_argument(
        "--date", type=str, default=None,
        help="Target date (YYYY-MM-DD). Default: today in Beijing.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Scrape and show results without writing files.",
    )
    parser.add_argument(
        "--index-only", action="store_true",
        help="Rebuild the date index from existing reports without fetching news.",
    )
    args = parser.parse_args()

    if args.index_only:
        update_archive_index()
        return

    # Load source config
    cfg = load_sources()
    log(f"📋 Loaded {len([s for s in cfg['sources'] if s.get('enabled', True)])} enabled sources from sources.json")

    # Determine target date
    if args.date:
        today = date.fromisoformat(args.date)
    else:
        today = datetime.now(BEIJING_TZ).date()

    date_str = today.strftime("%Y-%m-%d")
    start, end = date_range_for(today)
    log(f"📅 Date: {date_str} ({weekday_name(today)})")
    log(f"📡 Coverage: {start} → {end}")

    # Load dedup
    seen_urls = load_seen_urls()
    log(f"📁 Seen URLs in record: {len(seen_urls)}")

    # Check if report already exists for today
    report_path = ARCHIVE_DIR / f"{date_str}.json"
    if report_path.exists() and not args.dry_run:
        log(f"⚠️  Report for {date_str} already exists — will append new articles")

    # ── Fetch from all sources ───────────────────────────────────────────
    log("")
    log("🔍 Fetching news...")
    all_articles: List[Article] = []

    # Custom fetcher map — sources that need special handling
    custom_fetchers = {
        "Anthropic": fetch_anthropic,
        "OpenAI": fetch_openai,
    }

    for s in cfg["sources"]:
        if not s.get("enabled", True):
            continue

        name = s["name"]
        method = s.get("fetch_method")

        log(f"  ── {name} ────────────────────────")
        try:
            if method == "custom" and name in custom_fetchers:
                articles = custom_fetchers[name]()
            elif method == "rss":
                articles = fetch_rss_source(s)
            elif method == "scrape":
                articles = fetch_scrape_source(s)
            else:
                log(f"  ⚠ Unknown fetch_method '{method}' for {name}, skipping")
                continue

            log(f"  → Raw articles fetched: {len(articles)}")
            all_articles.extend(articles)
        except Exception as e:
            log(f"  ✗ Error fetching {name}: {e}")

    # X is collected from anonymous public profile pages only. Failures are
    # isolated per account so social availability never blocks site feeds.
    log("  ── Public X accounts ────────────────────────")
    x_articles = fetch_public_x_posts(log=log)
    log(f"  → Raw public X posts fetched: {len(x_articles)}")
    all_articles.extend(x_articles)

    # ── Filter by window + dedup FIRST ────────────────────────────────────
    # Do this before enrichment to avoid enriching articles we don't need
    log("")
    log("🔎 Filtering new articles...")
    window_articles = filter_by_window(all_articles, start, end, seen_urls)
    log(f"  → Articles within coverage window: {len(window_articles)}")

    # ── Enrich (get dates & summaries) only for filtered articles ────────
    log("")
    log("📝 Enriching article metadata...")
    enriched = enrich_articles(window_articles)
    # Some HTML sources only expose the date on the article page.
    new_articles = filter_by_window(enriched, start, end, seen_urls)
    log(f"  → After checking enriched dates: {len(new_articles)} articles")

    # Show results
    for art in new_articles:
        date_info = f" [{art['date']}]" if art.get("date") else ""
        platform_info = f"/{art['platform']}" if art.get("platform") else ""
        log(f"    • [{art['source']}{platform_info}]{date_info} {art['title']}")

    # ── Generate report ──────────────────────────────────────────────────
    log("")
    if not new_articles:
        log("📭 No new articles found — no report generated.")
        return

    if args.dry_run:
        log("🏁 Dry-run mode — files not written.")
        log(f"  Would generate: {report_path}")
        log(f"  Would add {len(new_articles)} URLs to dedup")
        return

    edition = generate_edition(today, new_articles, cfg)
    if report_path.exists():
        # A rerun may find only articles added since the first run of the day.
        previous = json.loads(report_path.read_text(encoding="utf-8"))
        items_by_url = {item["url"].rstrip("/"): item for item in previous["items"]}
        items_by_url.update((item["url"].rstrip("/"), item) for item in edition["items"])
        edition["items"] = sorted(items_by_url.values(), key=lambda item: item["date"], reverse=True)
    write_archive_json(report_path, edition)
    log(f"✅ Report written: {report_path}")

    # ── Update dedup ─────────────────────────────────────────────────────
    update_seen_urls(seen_urls, new_articles)

    # Publish the new date only after the reader can fetch its complete edition.
    update_archive_index()

    # ── Summary ──────────────────────────────────────────────────────────
    log("")
    log("=" * 50)
    log("📊 SUMMARY")
    log(f"  Report: Archive/{date_str}.json")
    log(f"  Total new items: {len(new_articles)}")
    sources_found = set(art["source"] for art in new_articles)
    for s in sorted(sources_found):
        count = sum(1 for art in new_articles if art["source"] == s)
        log(f"    - {s}: {count}")
    log("  Archive index refreshed")
    log("=" * 50)


if __name__ == "__main__":
    main()
