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
CATEGORY_LABELS = {"Tech": "TECH", "AI": "AI", "Business": "BUSINESS", "Sports": "SPORTS"}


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
