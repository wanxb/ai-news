# 📰 AI News

Daily AI news aggregator and GitHub ranking for AI-related repositories.

A static timeline site deployed on **Cloudflare Pages** — zero backend, zero build step.
Auto-scraped and updated every day at 07:00 Beijing time via **GitHub Actions**.

## Structure

```
├── index.html               # Standalone and embedded reader
├── reader.css / reader.js   # Reader layout and behavior
├── github-ranking.json      # Last complete ranking
├── Archive/                  # Daily edition data (YYYY-MM-DD.json)
│   ├── 2026-07-01.json
│   └── ...
├── scripts/
│   ├── fetch_news.py        # News scraper & report generator
│   ├── github_ranking.py    # GH Archive aggregation and GitHub metadata
│   ├── social_sources.py    # Anonymous public social-media collectors
│   ├── sources.json         # Official website/feed source definitions
│   ├── tests/               # Offline parser and report tests
│   └── requirements.txt     # Python dependencies
├── .github/workflows/
│   └── daily-news.yml       # Scheduled scraper + deploy pipeline
├── wrangler.toml            # Cloudflare Pages config
└── package.json
```

## How it works

1. **GitHub Actions** triggers daily at 07:00 China time (23:00 UTC previous day)
2. **`fetch_news.py`** reads the publishers in `scripts/sources.json`. Shared changelogs use categories or titles to select product updates. For research blogs with dated cards, the collector uses the date on the listing.
3. **`social_sources.py`** anonymously reads recent public X profile data for the
   official international company accounts. It uses no API token, cookie, or login.
4. Filters by coverage window (Mon = catch up weekends; other days = last 1–2 days).
5. Removes replies, reposts, previously seen URLs, and duplicate URLs in the same run.
6. Generates `Archive/YYYY-MM-DD.json` with website and X items grouped by company,
   then updates `Archive/index.json`.
7. Commits changes and auto-deploys to **Cloudflare Pages**.

## GitHub ranking

The workflow counts distinct users who starred each public repository in the previous
Beijing date, the last 7 complete dates, and the last 30 complete dates. It screens the
top 150 candidates per window, including ties, and publishes up to 20 AI-related matches.
The reader opens dated editions in the archive using the shared layout.

The job reads hourly files from [GH Archive](https://www.gharchive.org/) and repository
metadata from the GitHub API. It keeps the previous ranking if the data source is unavailable.
The runner caches compact event data outside the published directory. If the automatic
workflow token cannot read public metadata, configure the optional AI_NEWS_RANKING_TOKEN
for public repository reads.

The reader at / supports ?embed=1, which shares the entire page with Bing Works.

## Quick Start

### 1. Local testing

```bash
pip install -r scripts/requirements.txt

# Run for today in Beijing
python scripts/fetch_news.py

# Dry run (preview without writing)
python scripts/fetch_news.py --dry-run

# Run for a specific date
python scripts/fetch_news.py --date 2026-07-01

# Run the offline parser and report tests
python -m unittest discover -s scripts/tests -v
```

### 2. Local preview

```bash
npm install
npm run dev
```
Opens a local dev server with live-reload at `localhost:8788`.

### 3. Deploy to Cloudflare Pages

```bash
# First deployment (creates the project)
npx wrangler pages deploy . --project-name ai-news

# Subsequent deployments
npm run deploy
```

After first deploy, you'll get a `https://ai-news.pages.dev` URL.
To use a custom domain, uncomment the `routes` section in `wrangler.toml`.

### 4. Set up GitHub Actions automation

| Step | Action |
|---|---|
| 1 | Push this repo to GitHub |
| 2 | In repo **Settings → Secrets and variables → Actions**, add: |
| | `CLOUDFLARE_API_TOKEN` — Cloudflare API token with Pages write permission |
| | `CLOUDFLARE_ACCOUNT_ID` — your Cloudflare account ID |
| 3 | The workflow runs automatically every day at 07:00 China time |
| 4 | Or trigger manually: **Actions → Daily AI News → Run workflow** |

> **Note:** News and social collection use public HTTP requests only; no collection
> API keys are needed. X can change or restrict its anonymous profile response at any
> time. An unavailable account is skipped without blocking other sources or the daily
> report. The Cloudflare secrets above are used only for deployment.

## Coverage Window

| Run day | Looks back |
|---------|-----------|
| Monday  | Saturday – Monday (catch up weekends) |
| Tue–Sat | Previous day – today (1 day) |
| Sunday  | Saturday – Sunday (2 days) |
