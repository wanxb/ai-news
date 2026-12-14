"""Update the AI repository ranking from complete GH Archive UTC hours."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time, timedelta, timezone
import gzip
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from time import sleep

import requests


ROOT = Path(__file__).resolve().parents[1]
BEIJING = timezone(timedelta(hours=8), "Asia/Shanghai")
HOUR = timedelta(hours=1)
PERIODS = {"day": 1, "week": 7, "month": 30}
CANDIDATES = 150
LIMIT = 20
AI_TOPICS = re.compile(
    r"\b(ai|artificial intelligence|agents? skills?|agentic|llms?|large language models?|"
    r"generative ai|machine learning|deep learning|transformers?|inference|"
    r"language models?|neural networks?|computer vision|diffusion|"
    r"coding agents?|model context protocol|mcp|rag|ollama|openai|"
    r"claude|codex|gemini|opencode|hugging face|whisper|asr)\b",
    re.IGNORECASE,
)


def midnight(day):
    return datetime.combine(day, time.min, BEIJING).astimezone(timezone.utc)


def read_events(compressed):
    """Retain just the timestamp and stable IDs needed to count unique users."""
    import io

    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as source:
        for line in source:
            if b'"WatchEvent"' not in line:
                continue
            event = json.loads(line)
            if event["type"] == "WatchEvent" and event["payload"].get("action") == "started":
                yield [event["created_at"], event["repo"]["id"], event["actor"]["id"]]


def request(url, *, headers=None, missing=()):
    """Retry transient data-provider failures without exposing credentials in logs."""
    for attempt in range(3):
        try:
            response = requests.get(url, headers=headers, timeout=(8, 30))
            if response.status_code in missing:
                return None
            response.raise_for_status()
            return response
        except requests.HTTPError as error:
            status = error.response.status_code
            if status < 500 and status != 429 or attempt == 2:
                raise
        except requests.RequestException:
            if attempt == 2:
                raise
        sleep(2 ** attempt)
    raise RuntimeError("Data provider unavailable")


def replace_bytes(path, data):
    """Publish only a complete file, including when two refreshes overlap."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as pending:
        pending.write(data)
    temp_path = Path(pending.name)
    try:
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def load_hour(hour, cache):
    key = f"{hour:%Y-%m-%d}-{hour.hour}"
    path = cache / (key + ".json.gz")
    if path.exists():
        try:
            return json.loads(gzip.decompress(path.read_bytes()))
        except (OSError, EOFError, ValueError):
            pass  # A corrupt cache entry can be replaced by the original archive.
    url = f"https://data.gharchive.org/{key}.json.gz"
    try:
        response = request(url)
        events = list(read_events(response.content))
    except (requests.RequestException, OSError, EOFError, ValueError, KeyError) as error:
        raise RuntimeError(f"GH Archive hour {key} unavailable: {error}") from error
    replace_bytes(path, gzip.compress(json.dumps(events, separators=(",", ":")).encode()))
    return events


def count_periods(events, through):
    """Use closed Beijing dates and deduplicate a user across the entire selected window."""
    end = midnight(through + timedelta(days=1))
    starts = {key: midnight(through - timedelta(days=days - 1)) for key, days in PERIODS.items()}
    by_repo = {key: defaultdict(set) for key in PERIODS}
    for stamp, repo_id, actor_id in events:
        moment = datetime.fromisoformat(stamp)
        if moment >= end:
            continue
        for key, start in starts.items():
            if moment >= start:
                by_repo[key][repo_id].add(actor_id)
    return {
        key: sorted(((repo, len(users)) for repo, users in counts.items()), key=lambda row: (-row[1], row[0]))
        for key, counts in by_repo.items()
    }


def describe_repo(repo_id, token):
    # Only the server-side job receives the GitHub read credential. Public output has repository metadata only.
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "AI-News-Ranking"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = request(f"https://api.github.com/repositories/{repo_id}", headers=headers, missing=(404, 410, 451))
    if response is None:
        return None
    repo = response.json()
    if repo.get("private") or repo.get("fork") or repo.get("archived") or repo.get("disabled"):
        return None
    name = repo["full_name"]
    description = " ".join((repo.get("description") or "").split())[:320]
    evidence = " ".join([name.split("/")[-1], description, *repo.get("topics", [])]).replace("-", " ").replace("_", " ")
    if not AI_TOPICS.search(evidence):
        return None
    return {"name": name, "description": description, "language": repo.get("language")}


def collect(through, cache, workers, token):
    end = midnight(through + timedelta(days=1))
    start = end - timedelta(days=max(PERIODS.values()))
    # Include the next full UTC hour to catch recorded events delayed past the Beijing cutoff.
    hours = [start + index * HOUR for index in range(int((end - start) / HOUR) + 1)]
    events = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = [pool.submit(load_hour, hour, cache) for hour in hours]
        for finished, future in enumerate(as_completed(pending), 1):
            events.extend(future.result())
            if finished % 48 == 0 or finished == len(pending):
                print(f"GH Archive: {finished}/{len(pending)} hours", flush=True)

    counts = count_periods(events, through)
    for key, rows in counts.items():
        if not rows:
            raise RuntimeError(f"No Star events in the {key} window")
    top = {}
    for key, rows in counts.items():
        # Include ties at the eligibility cutoff before stable ordering by current repository name.
        cutoff = rows[min(CANDIDATES, len(rows)) - 1][1]
        top[key] = [(repo, count) for repo, count in rows if count >= cutoff]
    ids = {repo for rows in top.values() for repo, _ in rows}
    print(f"GitHub metadata: {len(ids)} candidate repositories", flush=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        metadata = dict(zip(ids, pool.map(lambda repo_id: describe_repo(repo_id, token), ids)))

    periods = {}
    for key, rows in top.items():
        entries = [dict(metadata[repo], stars=stars) for repo, stars in rows if metadata[repo]]
        entries.sort(key=lambda row: (-row["stars"], row["name"].casefold()))
        periods[key] = {
            "start": (through - timedelta(days=PERIODS[key] - 1)).isoformat(),
            "end": through.isoformat(),
            "rows": entries[:LIMIT],
        }
    if not any(period["rows"] for period in periods.values()):
        raise RuntimeError("No AI repositories resolved. Check GitHub API access before replacing the previous ranking.")
    return {
        "version": 1,
        "through": through.isoformat(),
        "timezone": "Asia/Shanghai",
        "candidatesPerPeriod": CANDIDATES,
        "periods": periods,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=date.fromisoformat, default=datetime.now(BEIJING).date() - timedelta(days=1))
    parser.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "ai-news-gharchive-v1")
    parser.add_argument("--workers", type=int, choices=range(1, 33), default=12)
    parser.add_argument("--output", type=Path, default=ROOT / "github-ranking.json")
    args = parser.parse_args()
    if args.through >= datetime.now(BEIJING).date():
        parser.error("--through must be a closed Beijing date")
    if args.output.exists():
        existing = json.loads(args.output.read_text(encoding="utf-8"))
        if existing.get("version") == 1 and existing.get("through", "") >= args.through.isoformat():
            print(f"Ranking already available through {existing['through']}")
            return
    try:
        result = collect(args.through, args.cache, args.workers, os.environ.get("AI_NEWS_GITHUB_TOKEN"))
        replace_bytes(args.output, (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())
        # Retain a rolling window without including cached public event records in the site deployment.
        keep_from = args.through - timedelta(days=max(PERIODS.values()) + 3)
        for entry in args.cache.glob("????-??-??-*.json.gz"):
            if entry.name[:10] < keep_from.isoformat():
                entry.unlink(missing_ok=True)
    except (requests.RequestException, RuntimeError, OSError, ValueError, KeyError) as error:
        print(f"Ranking not updated: {error}", file=sys.stderr)
        return 1
    print(f"Ranking written: {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
