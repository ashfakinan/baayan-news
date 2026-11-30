import hashlib
import json
import os
from datetime import datetime, timezone

DATA_DIR = "data"
CARDS_DIR = "cards"
SEEN_PATH = f"{DATA_DIR}/seen.json"
LATEST_PATH = f"{DATA_DIR}/latest.json"
DRAFTS_PATH = f"{DATA_DIR}/drafts.json"
POSTED_PATH = f"{DATA_DIR}/posted.json"

# Card label shown on the image
CATEGORY_LABELS = {"Tech": "TECH", "AI": "AI", "Business": "BUSINESS", "Sports": "SPORTS", "Jobs": "JOBS"}

# The 3 caption questions per category (fixed, written by code, not by AI)
_GENERAL = ["এটা কী?", "আমার কী লাভ-ক্ষতি?", "এখন কী হবে?"]
QUESTIONS = {
    "Tech": _GENERAL,
    "AI": _GENERAL,
    "Business": _GENERAL,
    "Sports": ["কী হয়েছে?", "কেন গুরুত্বপূর্ণ?", "এরপর কী?"],
    "Jobs": ["কী হয়েছে?", "কাদের ওপর প্রভাব?", "করণীয় কী?"],
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def item_id(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]


def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
