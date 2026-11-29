import json
import os
from datetime import datetime, timezone
import feedparser
from rapidfuzz import fuzz

AI_FEEDS = [
    ("OpenAI Blog", "https://openai.com/news/rss.xml"),
    ("Google AI Blog", "https://blog.google/technology/ai/rss/"),
    ("Anthropic News", "https://www.anthropic.com/rss.xml"),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
]

DATA_PATH = "data/seen.json"
POOL_PATH = "data/pool_ai.json"
MAX_PER_RUN = 5
TITLE_SIMILARITY_THRESHOLD = 82


def load_seen(path: str) -> dict:
    if not os.path.exists(path):
        return {"seen_urls": [], "seen_titles": []}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return {
        "seen_urls": list(dict.fromkeys(data.get("seen_urls", []))),
        "seen_titles": list(dict.fromkeys(data.get("seen_titles", []))),
    }


def save_seen(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data["seen_urls"] = data["seen_urls"][-2000:]
    data["seen_titles"] = data["seen_titles"][-2000:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def update_pool(path: str, new_items: list[dict]) -> None:
    existing = []
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                existing = json.load(f).get("items", [])
        except Exception:
            existing = []
    by_url = {item.get("url"): item for item in existing if item.get("url")}
    for item in new_items:
        if item.get("url"):
            by_url[item["url"]] = item
    merged = list(by_url.values())[-10:]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "count": len(merged),
                "items": merged,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )


def is_duplicate(url: str, title: str, seen: dict) -> bool:
    clean_url = (url or "").strip()
    clean_title = " ".join((title or "").lower().split())
    if not clean_url or not clean_title:
        return True
    if clean_url in seen["seen_urls"]:
        return True
    for old_title in seen["seen_titles"]:
        if fuzz.token_sort_ratio(clean_title, old_title.lower()) >= TITLE_SIMILARITY_THRESHOLD:
            return True
    return False


def score_entry(entry: dict, index_in_feed: int) -> int:
    title = (entry.get("title") or "").lower()
    score = max(0, 20 - index_in_feed)
    high_signal_terms = [
        "launch", "release", "model", "gpt", "gemini", "claude",
        "open source", "api", "agent", "regulation", "safety", "breakthrough"
    ]
    for term in high_signal_terms:
        if term in title:
            score += 4
    return score


def collect_ai_news() -> list[dict]:
    seen = load_seen(DATA_PATH)
    candidates = []

    for source_name, feed_url in AI_FEEDS:
        try:
            parsed = feedparser.parse(feed_url)
            for idx, item in enumerate(parsed.entries[:15]):
                title = (item.get("title") or "").strip()
                link = (item.get("link") or "").strip()
                summary = (item.get("summary") or "").strip()
                published = (item.get("published") or item.get("updated") or "").strip()

                if is_duplicate(link, title, seen):
                    continue

                candidates.append({
                    "category": "Tech/AI",
                    "source": source_name,
                    "title": title,
                    "url": link,
                    "published": published,
                    "summary": summary[:400],
                    "score": score_entry(item, idx),
                })
        except Exception as exc:
            print(f"[WARN] Failed feed {source_name}: {exc}")

    candidates.sort(key=lambda x: x["score"], reverse=True)
    selected = candidates[:MAX_PER_RUN]

    for item in selected:
        seen["seen_urls"].append(item["url"])
        seen["seen_titles"].append(item["title"])

    save_seen(DATA_PATH, seen)
    update_pool(POOL_PATH, selected)
    return selected


def main() -> None:
    items = collect_ai_news()
    output = {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "count": len(items),
        "items": items,
    }
    os.makedirs("data", exist_ok=True)
    with open("data/latest_ai.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Collected {len(items)} new Tech/AI items.")


if __name__ == "__main__":
    main()
