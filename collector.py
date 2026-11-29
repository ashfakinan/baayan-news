"""Collects fresh news from RSS feeds (Tech, AI, Business, Sports)."""
import re
import time
from html import unescape

import feedparser
from rapidfuzz import fuzz

from common import SEEN_PATH, LATEST_PATH, item_id, load_json, now_iso, save_json

FEEDS = {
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
    "AI": ["launch", "release", "model", "gpt", "gemini", "claude", "open source", "agent", "safety", "api"],
    "Tech": ["launch", "chip", "iphone", "android", "security", "breach", "release", "update", "app"],
    "Business": ["record", "profit", "revenue", "acquire", "ipo", "layoff", "funding", "raises", "market", "bank"],
    "Sports": ["bangladesh", "world cup", "final", "champions league", "cricket", "wins", "beat", "premier league"],
}

MAX_PER_CATEGORY = 2
MAX_AGE_HOURS = 48
TITLE_SIMILARITY = 82
UA = "Mozilla/5.0 (compatible; BaayanBot/1.0)"


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return " ".join(unescape(text).split())


def age_hours(entry) -> float | None:
    ts = entry.get("published_parsed") or entry.get("updated_parsed")
    if not ts:
        return None
    return max(0.0, (time.time() - time.mktime(ts)) / 3600)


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


def collect() -> list[dict]:
    seen = load_json(SEEN_PATH, {"seen_urls": [], "seen_titles": []})
    selected: list[dict] = []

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
                    age = age_hours(e)
                    if age is not None and age > MAX_AGE_HOURS:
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
                        "summary": clean(e.get("summary"))[:500],
                        "score": score(category, title, age, idx),
                    })
            except Exception as exc:
                print(f"[WARN] Feed failed {source}: {exc}")

        candidates.sort(key=lambda x: x["score"], reverse=True)
        picked: list[dict] = []
        for c in candidates:
            if len(picked) >= MAX_PER_CATEGORY:
                break
            if any(fuzz.token_sort_ratio(c["title"].lower(), p["title"].lower()) >= TITLE_SIMILARITY for p in picked):
                continue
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
