"""BAAYAN book-video pipeline: shared settings and helpers.

One public-domain book is cut into episodes. Each episode becomes one short Bangla Reel.
State lives in data/book_episodes.json. Voice, CTA and pacing live in data/book/config.json
(edit that file on GitHub to change them, no code needed).
"""
import hashlib
import os
import re

from common import load_json, now_iso, save_json  # noqa: F401  (re-exported for the other book_* files)

BOOK = {
    "id": "as-a-man-thinketh",
    "title_en": "As a Man Thinketh",
    "author_en": "James Allen",
    "text_path": "data/book/as_a_man_thinketh.txt",
}
EPISODES_PATH = "data/book_episodes.json"
CONFIG_PATH = "data/book/config.json"
REELS_DIR = "reels"
CHUNK_WORDS = int(os.environ.get("BOOK_CHUNK_WORDS", "420"))  # target words of book text per episode
MIN_CHUNK_WORDS = 120

DEFAULT_CONFIG = {
    "voice": "bn-BD-NabanitaNeural",   # or bn-BD-PradeepNeural (male). Run the "Voice test" workflow to listen.
    "rate": "+0%",                     # speaking speed, for example "-8%" (slower) or "+5%" (faster)
    "cta_mode": "follow",              # follow | nivanto | custom | rotate (Nivanto CTA on every cta_every-th episode)
    "cta_every": 4,
    "cta_follow_voice": "প্রতিদিন একটি করে বইয়ের আইডিয়া। ফলো করে রাখুন বয়ান।",
    "cta_follow_screen": "প্রতিদিন একটি বইয়ের আইডিয়া\nফলো করুন: বয়ান",
    "cta_nivanto_voice": "এই ভিডিওটা নিজে নিজেই তৈরি হয়েছে। এমন অটোমেশন চাইলে নিভান্টোতে মেসেজ করুন।",
    "cta_nivanto_screen": "এই ভিডিও বানিয়েছে অটোমেশন\nচাইলে মেসেজ করুন: Nivanto",
    "cta_custom_voice": "",
    "cta_custom_screen": "",
}

HASHTAGS = "#বই #BookSummary #SelfImprovement #বইপড়া #বয়ান"
KEYWORD_LINE = "বয়ান (BAAYAN): প্রতিদিন একটি বইয়ের আইডিয়া, সহজ বাংলায়"

_BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")


def bn_num(n) -> str:
    return str(n).translate(_BN_DIGITS)


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    user = load_json(CONFIG_PATH, {})
    if isinstance(user, dict):
        cfg.update({k: v for k, v in user.items() if v not in (None, "")})
    return cfg


def cta(cfg: dict, index: int = 0) -> tuple[str, str]:
    """(voice, screen) for the closing scene. Mode "rotate" = Nivanto CTA on every Nth episode, follow CTA otherwise."""
    mode = cfg.get("cta_mode", "follow")
    if mode == "rotate":
        every = int(cfg.get("cta_every", 4) or 4)
        mode = "nivanto" if index and index % every == 0 else "follow"
    if mode not in ("follow", "nivanto", "custom"):
        mode = "follow"
    voice, screen = cfg.get(f"cta_{mode}_voice", ""), cfg.get(f"cta_{mode}_screen", "")
    if not voice or not screen:
        voice, screen = cfg["cta_follow_voice"], cfg["cta_follow_screen"]
    return voice, screen


# ---------------------------------------------------------------------------
# Book text -> episodes
# ---------------------------------------------------------------------------
_DROP_START = ("produced by", "transcriber", "[illustration", "e-text prepared", "project gutenberg",
               "updated editions", "this ebook", "***")


def clean_book_text(raw: str) -> str:
    """Strip the Project Gutenberg header/footer. Works on files without the markers too."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    m = re.search(r"\*\*\*\s*START OF (?:THE |THIS )?PROJECT GUTENBERG[^\n]*\n", text, re.I)
    if m:
        text = text[m.end():]
    m = re.search(r"\*\*\*\s*END OF (?:THE |THIS )?PROJECT GUTENBERG", text, re.I)
    if m:
        text = text[: m.start()]
    return text.strip()


def paragraphs(text: str) -> list[str]:
    out = []
    for block in re.split(r"\n\s*\n", text):
        p = " ".join(line.strip() for line in block.split("\n") if line.strip())
        p = re.sub(r"\s+", " ", p).strip()
        if not p or p.lower().startswith(_DROP_START):
            continue
        out.append(p)
    return out


def plan_episodes(raw_text: str, target_words: int = CHUNK_WORDS) -> list[dict]:
    """Cut the book into passages of about target_words, never splitting a paragraph."""
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_words = 0
    for p in paragraphs(clean_book_text(raw_text)):
        cur.append(p)
        cur_words += len(p.split())
        if cur_words >= target_words:
            chunks.append(cur)
            cur, cur_words = [], 0
    if cur:
        if chunks and cur_words < MIN_CHUNK_WORDS:
            chunks[-1].extend(cur)       # a tiny tail joins the previous episode
        elif cur_words >= MIN_CHUNK_WORDS:
            chunks.append(cur)
    episodes = []
    for i, paras in enumerate(chunks, start=1):
        src = "\n\n".join(paras)
        episodes.append({
            "id": f"ep{i:02d}", "index": i, "words": len(src.split()), "source": src,
            "status": "pending", "attempts": 0,
        })
    return episodes


def text_sha(raw: str) -> str:
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def load_episodes() -> dict:
    return load_json(EPISODES_PATH, {})


def save_episodes(data: dict) -> None:
    save_json(EPISODES_PATH, data)


def find_episode(data: dict, ep_id: str) -> dict | None:
    for ep in data.get("episodes", []):
        if ep["id"] == ep_id:
            return ep
    return None


def next_episode(data: dict, forced: str = "") -> dict | None:
    """The first episode (in book order) that is not posted or skipped yet."""
    eps = sorted(data.get("episodes", []), key=lambda e: e["index"])
    if forced:
        return find_episode(data, forced)
    for ep in eps:
        if ep.get("status") not in ("posted", "skipped"):
            return ep
    return None


# ---------------------------------------------------------------------------
# Caption (same text for Instagram and Facebook)
# ---------------------------------------------------------------------------
def build_caption(ep: dict) -> str:
    s = ep["script"]
    head = "\n".join([
        s["title"], "", s["caption"], "",
        f"বই: {BOOK['title_en']} — {BOOK['author_en']} (পাবলিক ডোমেইন)",
        f"বইয়ের শিক্ষা, পর্ব {bn_num(ep['index'])}",
    ])
    tail = f"\n\n{KEYWORD_LINE}\n\n{HASHTAGS}"
    if len(head) + len(tail) > 2000:
        head = head[: 2000 - len(tail) - 1].rstrip() + "…"
    return head + tail
