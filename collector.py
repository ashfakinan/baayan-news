"""Collects fresh news from RSS feeds (Jobs, AI, Tech, Business, Sports)."""
import re
import time
from html import unescape

import feedparser
import requests
import trafilatura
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
        ("The Daily Star", "https://www.thedailystar.net/tech-startup/rss.xml"),
    ],
    "Business": [
        ("BBC", "https://feeds.bbci.co.uk/news/business/rss.xml"),
        ("CNBC", "https://www.cnbc.com/id/10001147/device/rss/rss.html"),
        ("TechCrunch", "https://techcrunch.com/category/startups/feed/"),
        ("The Daily Star", "https://www.thedailystar.net/business/rss.xml"),
        ("TBS News", "https://www.tbsnews.net/rss.xml"),
    ],
    "Sports": [
        ("BBC Sport", "https://feeds.bbci.co.uk/sport/rss.xml"),
        ("BBC Cricket", "https://feeds.bbci.co.uk/sport/cricket/rss.xml"),
        ("BBC Football", "https://feeds.bbci.co.uk/sport/football/rss.xml"),
        ("ESPN", "https://www.espn.com/espn/rss/news"),
        ("The Daily Star", "https://www.thedailystar.net/sports/rss.xml"),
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

# Titles we never want (videos, reviews, shopping deals, horoscopes)
JUNK_RE = re.compile(
    r"^(watch|listen|review|quiz|podcast|gallery|video)\s*:"
    r"|\b(best|top)\b.*\bdeals?\b|\bcoupons?\b|\bgift guide\b|\bhoroscope\b",
    re.I,
)

# Business stories must show a business/money signal in title or summary
BUSINESS_REQUIRED = [
    "profit", "revenue", "sales", "shares", "stock", "market", "invest", "fund", "raises", "billion",
    "million", "$", "£", "€", "inflation", "interest rate", "tax", "econom", "bank", "ipo", "acquir",
    "merger", "earnings", "price", "startup", "ceo", "trade", "tariff", "gdp", "layoff", "debt",
    "loan", "bitcoin", "crypto", "profit",
]

# ---------- relevance for Bangladeshi readers ----------
BD_SOURCES = {"The Daily Star", "TBS News", "Dhaka Tribune"}
BD_RE = re.compile(
    r"\b(bangladesh\w*|dhaka|chattogram|chittagong|bkash|nagad|grameenphone|robi|banglalink|taka|bdt|"
    r"freelanc\w*|outsourc\w*|remote work)\b", re.I)
# Big global names/topics a Bangladeshi reader cares about (Tech, Business, Jobs need one of these or a BD word)
MAJOR_RE = re.compile(
    r"\b(openai|chatgpt|gpt|gemini|claude|anthropic|google|apple|iphone|ipad|samsung|microsoft|windows|meta|"
    r"facebook|instagram|whatsapp|tiktok|youtube|amazon|nvidia|tesla|spacex|starlink|musk|xai|grok|deepseek|"
    r"huawei|xiaomi|oppo|vivo|realme|android|chips?|amd|intel|qualcomm|netflix|linkedin|paypal|binance|"
    r"bitcoin|crypto|playstation|nintendo|sony|gta|oil|dollar|imf|inflation|tariffs?|recession|gold|"
    r"world bank|interest rates?|federal reserve)\b", re.I)
# No politics
POLITICS_RE = re.compile(
    r"\b(election|elections|vote|voting|ballot|parliament|minister|ministers|prime minister|cabinet|"
    r"bnp|awami|jamaat|politic\w*|opposition party)\b", re.I)
# Sports: only what Bangladeshi fans follow
SPORTS_OK = re.compile(
    r"\b(cricket|bangladesh\w*|world cup|fifa|champions league|premier league|la liga|serie a|bundesliga|"
    r"messi|ronaldo|neymar|mbappe|haaland|salah|bellingham|vinicius|barcelona|real madrid|manchester united|"
    r"manchester city|man utd|man city|liverpool|arsenal|chelsea|tottenham|bayern|psg|juventus|argentina|brazil|"
    r"ipl|bpl|asia cup|t20|odi|icc|ashes|tamim|shakib|mustafizur|mushfiqur|litton|taskin)\b", re.I)
SPORTS_BLOCK = re.compile(
    r"\b(rugby|nfl|nba|wnba|mlb|nhl|motogp|darts|snooker|netball|golf|super bowl|nations championship|"
    r"ice hockey|college football|american football|baseball|touchdown|quarterback)\b", re.I)
BD_BOOST = 40
# Things a young reader can actually use: free tools, price/access changes, student/freelance angles
USEFUL_RE = re.compile(
    r"\b(free|open[- ]source|cheaper|price cut|price drop|pricing|discount|student\w*|freelanc\w*|"
    r"available (now|today|globally)|rolls? out|rolling out|launch\w*|now (lets|allows)|how to|"
    r"salary|hiring|layoffs?|bkash|nagad|bangladesh\w*)\b", re.I)
USEFUL_BOOST = 12
AI_SOURCES = {"OpenAI", "Google AI", "Anthropic"}


def relevant(category: str, source: str, title: str, summary: str) -> bool:
    blob = f"{title} {summary}"
    if POLITICS_RE.search(blob):
        return False
    if category == "Sports":
        if SPORTS_BLOCK.search(blob):
            return False
        return bool(SPORTS_OK.search(blob))
    if category == "AI":
        return True  # AI is the beat; Bangladesh stories still get a score boost
    if source in BD_SOURCES or source in AI_SOURCES:
        return True
    return bool(BD_RE.search(blob) or MAJOR_RE.search(blob))


STOP = set("""the and for with from that this has have are was were will its his her their not but into over
after before about than more new says say said launch launches launched announces announced reportedly report
reports best how why what who can could may get gets now just first all out one two you your our been also amid
watch week today again still very over under between during against while""".split())

# Collect a few extra: the writer scores usefulness and skips weak stories, so quality beats volume.
MAX_PER_CATEGORY = {"Jobs": 1, "Sports": 1, "AI": 3, "Tech": 3, "Business": 2}
DEFAULT_MAX = 2
MAX_AGE_HOURS = 48
TITLE_SIMILARITY = 92  # near-identical titles only; reworded copies are caught by same_story()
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


def story_tokens(title: str) -> set[str]:
    """Meaningful words of a title: no stop words, no tiny words (numbers are kept)."""
    toks = re.findall(r"[a-z0-9]+", title.lower())
    return {t for t in toks if t not in STOP and (len(t) >= 3 or t.isdigit())}


def same_story(a: set[str], b: set[str]) -> bool:
    """Same story = at least 3 shared meaningful words and 60% of the shorter title. Numbers must not clash."""
    if not a or not b:
        return False
    shared = a & b
    if len(shared) < 3 or len(shared) / min(len(a), len(b)) < 0.6:
        return False
    na = {t for t in a if t.isdigit()}
    nb = {t for t in b if t.isdigit()}
    if na and nb and not (na & nb):
        return False
    return True


def is_duplicate(url: str, title: str, seen: dict, extra_titles: list[str]) -> bool:
    t = " ".join(title.lower().split())
    if not url or not t or url in seen["seen_urls"]:
        return True
    toks = story_tokens(title)
    for old in seen["seen_titles"][-400:] + extra_titles:
        if fuzz.token_sort_ratio(t, old.lower()) >= TITLE_SIMILARITY or same_story(toks, story_tokens(old)):
            return True
    return False


def score(category: str, title: str, age: float | None, idx: int, source: str = "", summary: str = "") -> float:
    s = max(0, 10 - idx)
    if source in BD_SOURCES or BD_RE.search(f"{title} {summary}"):
        s += BD_BOOST
    s += max(0, 30 - (age if age is not None else 24) / 2)
    low = title.lower()
    s += sum(4 for k in KEYWORDS[category] if k in low)
    if category != "Sports" and USEFUL_RE.search(f"{title} {summary}"):
        s += USEFUL_BOOST
    return s


def fetch_text(url: str, fallback: str) -> str:
    """Full article text for the writer. Falls back to the RSS summary if the page cannot be read."""
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=20)
        if r.ok:
            txt = trafilatura.extract(r.text, include_comments=False, include_tables=False) or ""
            txt = " ".join(txt.split())
            if len(txt) > len(fallback):
                return txt[:4000]
    except Exception as exc:
        print(f"[WARN] Article fetch failed {url[:60]}: {exc}")
    return fallback


def count_sources(title: str, pool: list[tuple[str, str]]) -> list[str]:
    toks = story_tokens(title)
    return sorted({p for p, pt in pool if same_story(toks, story_tokens(pt))})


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
                    if JUNK_RE.search(title):
                        continue
                    if not relevant(category, source, title, summary):
                        continue
                    if category == "Business":
                        blob = f"{title} {summary}".lower()
                        if not any(w in blob for w in BUSINESS_REQUIRED):
                            continue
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
                        "score": score(category, title, age, idx, source, summary),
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
            ct = story_tokens(c["title"])
            if any(fuzz.token_sort_ratio(c["title"].lower(), s["title"].lower()) >= TITLE_SIMILARITY
                   or same_story(ct, story_tokens(s["title"])) for s in taken):
                continue
            c["sources"] = count_sources(c["title"], pool)
            c["sources_count"] = max(1, len(c["sources"]))
            picked.append(c)
        print(f"{category}: {len(picked)} new")
        selected.extend(picked)

    for it in selected:
        it["text"] = fetch_text(it["url"], it["summary"])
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
