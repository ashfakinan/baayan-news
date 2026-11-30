"""Collects fresh news from RSS feeds (Jobs, AI, Tech, Business, Sports)."""
import re
import time
from html import unescape

import feedparser
from rapidfuzz import fuzz

from common import SEEN_PATH, LATEST_PATH, item_id, load_json, now_iso, save_json

# Jobs is first on purpose: layoff/hiring stories go to Jobs, not Business.
FEEDS = {
    "Jobs": [
        ("TechCrunch", "https://techcrunch.com/tag/layoffs/feed/"),
        ("BBC", "https://feeds.bbci.co.uk/news/business/rss.xml"),
        ("CNBC", "https://www.cnbc.com/id/10001147/device/rss/rss.html"),
        ("The Daily Star", "https://www.thedailystar.net/business/rss.xml"),
    ],
    "AI": [
        ("OpenAI", "https://openai.com/news/rss.xml"),
        ("Google AI", "https://blog.google/technology/ai/rss/"),
        ("Anthropic", "https://www.anthropic.com/rss.xml"),
        ("TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/"),
        ("The Verge", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ],
    "Tech": [
        ("The Verge", "https://www.theverge.com/rss/index.xml"),
        ("TechCrunch", "https://techcrunch.com/feed/"),
        ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"),
    ],
    "Business": [
        ("BBC", "https://feeds.bbci.co.uk/news/business/rss.xml"),
        ("CNBC", "https://www.cnbc.com/id/10001147/device/rss/rss.html"),
        ("TechCrunch", "https://techcrunch.com/category/startups/feed/"),
    ],
    "Sports": [
        ("BBC Sport", "https://feeds.bbci.co.uk/sport/rss.xml"),
        ("BBC Cricket", "https://feeds.bbci.co.uk/sport/cricket/rss.xml"),
        ("BBC Football", "https://feeds.bbci.co.uk/sport/football/rss.xml"),
        ("ESPN", "https://www.espn.com/espn/rss/news"),
    ],
}

KEYWORDS = {
    "Jobs": ["layoff", "job cuts", "hiring", "workforce", "redundan", "recruit", "salary", "unemployment"],
    "AI": ["launch", "release", "model", "gpt", "gemini", "claude", "open source", "agent", "safety", "api"],
    "Tech": ["launch", "chip", "iphone", "android", "security", "breach", "release", "update", "app"],
    "Business": ["record", "profit", "revenue", "acquire", "ipo", "funding", "raises", "market", "bank"],
    "Sports": ["bangladesh", "world cup", "final", "champions league", "cricket", "wins", "beat", "premier league"],
}

# A story must contain one of these words to count as a Jobs story
JOBS_REQUIRED = ["layoff", "lay off", "laid off", "job", "hiring", "hires", "workforce", "redundan",
                 "recruit", "salary", "unemployment", "fired", "staff cuts", "employees"]

MAX_PER_CATEGORY = {"Jobs": 1}  # others use DEFAULT_MAX
DEFAULT_MAX = 2
MAX_AGE_HOURS = 48
TITLE_SIMILARITY = 82
SOURCE_MATCH = 68  # lower bar: same story, different wording
UA = "Mozilla/5.0 (compatible; BaayanBot/1.0)"


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return " ".join(unescape(text).split())


def age_hours(entry) -> float | None:
    ts = entry.get("published_parsed") or entry.get("updated_parsed")
    if not ts:
        return None
    return max(0.0, (time.time() - time.mktime(ts)) / 3600)


def pub(source: str) -> str:
    """Treat BBC Sport / BBC Cricket / BBC Football as one publisher."""
    return "BBC" if source.startswith("BBC") else source


def is_duplicate(url: str, title: str, seen: dict, extra_titles: list[str]) -> bool:
    t = " ".join(title.lower().split())
    if not url or not t or url in seen["seen_urls"]:
        return True
    for old in seen["seen_titles"][-400:] + extra_titles:
        if fuzz.token_sort_ratio(t, old.lower()) >= TITLE_SIMILARITY:
            return True
    return False


def score(category: str, title: str, age: float | None, idx: int) -> float:
    s = max(0, 10 - idx)
    s += max(0, 30 - (age if age is not None else 24) / 2)
    low = title.lower()
    s += sum(4 for k in KEYWORDS[category] if k in low)
    return s


def count_sources(title: str, pool: list[tuple[str, str]]) -> list[str]:
    t = title.lower()
    return sorted({p for p, pt in pool if fuzz.token_sort_ratio(t, pt) >= SOURCE_MATCH})


def collect() -> list[dict]:
    seen = load_json(SEEN_PATH, {"seen_urls": [], "seen_titles": []})
    pool: list[tuple[str, str]] = []  # (publisher, title) of everything fetched, for source counting
    cands: dict[str, list[dict]] = {}

    # Phase 1: fetch everything
    for category, feeds in FEEDS.items():
        candidates: list[dict] = []
        for source, url in feeds:
            try:
                parsed = feedparser.parse(url, agent=UA)
                if not parsed.entries:
                    print(f"[WARN] No entries: {source} ({category})")
                for idx, e in enumerate(parsed.entries[:15]):
                    title = clean(e.get("title"))
                    link = (e.get("link") or "").strip()
                    summary = clean(e.get("summary"))[:500]
                    age = age_hours(e)
                    if age is not None and age > MAX_AGE_HOURS:
                        continue
                    if title:
                        pool.append((pub(source), title.lower()))
                    if category == "Jobs":
                        blob = f"{title} {summary}".lower()
                        if not any(w in blob for w in JOBS_REQUIRED):
                            continue
                    if is_duplicate(link, title, seen, [c["title"] for c in candidates]):
                        continue
                    candidates.append({
                        "id": item_id(link),
                        "category": category,
                        "source": source,
                        "title": title,
                        "url": link,
                        "published": e.get("published") or e.get("updated") or "",
                        "summary": summary,
                        "score": score(category, title, age, idx),
                    })
            except Exception as exc:
                print(f"[WARN] Feed failed {source}: {exc}")
        cands[category] = candidates

    # Phase 2: pick. A story is used only once across ALL categories.
    selected: list[dict] = []
    for category, candidates in cands.items():
        candidates.sort(key=lambda x: x["score"], reverse=True)
        limit = MAX_PER_CATEGORY.get(category, DEFAULT_MAX)
        picked: list[dict] = []
        for c in candidates:
            if len(picked) >= limit:
                break
            taken = selected + picked
            if any(c["url"] == s["url"] for s in taken):
                continue
            if any(fuzz.token_sort_ratio(c["title"].lower(), s["title"].lower()) >= TITLE_SIMILARITY for s in taken):
                continue
            c["sources"] = count_sources(c["title"], pool)
            c["sources_count"] = max(1, len(c["sources"]))
            picked.append(c)
        print(f"{category}: {len(picked)} new")
        selected.extend(picked)

    for it in selected:
        seen["seen_urls"].append(it["url"])
        seen["seen_titles"].append(it["title"])
    seen["seen_urls"] = seen["seen_urls"][-3000:]
    seen["seen_titles"] = seen["seen_titles"][-3000:]
    save_json(SEEN_PATH, seen)
    return selected


if __name__ == "__main__":
    items = collect()
    save_json(LATEST_PATH, {"collected_at": now_iso(), "count": len(items), "items": items})
    print(f"Collected {len(items)} items total.")
