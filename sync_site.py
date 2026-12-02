"""Publishes new drafts to the BAAYAN website (Firestore) so every social post has a live page.

Secret: FIREBASE_SERVICE_ACCOUNT (full service-account JSON). Missing = skipped safely.
Writes data/synced.json = ids that are LIVE on the site (poster.py only posts these).
"""
import json
import os
from datetime import datetime, timezone

from common import DATA_DIR, DRAFTS_PATH, load_json, save_json

SYNCED_PATH = f"{DATA_DIR}/synced.json"
DB_ID = os.environ.get("FIREBASE_DATABASE_ID", "ai-studio-f3f5a80d-d28a-47af-9033-fdc2a8fd1671")
MAX_AGE_HOURS = 24
CATEGORY = {"Tech": "tech", "AI": "ai", "Business": "biz", "Sports": "sport", "Jobs": "jobs"}
STATUSES = {"নিশ্চিত", "আপডেট চলছে", "অনিশ্চিত"}


def clamp(s, n: int) -> str:
    return (s or "").strip()[:n]


def short(s: str, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def is_fresh(d: dict) -> bool:
    try:
        created = datetime.fromisoformat(d["created_at"])
        return (datetime.now(timezone.utc) - created).total_seconds() < MAX_AGE_HOURS * 3600
    except Exception:
        return False


def body_text(d: dict) -> str:
    parts = []
    if d.get("what"):
        parts.append(d["what"])
        if d.get("why"):
            parts.append("কেন জানবেন:\n" + d["why"])
        if d.get("action"):
            parts.append("আপনি যা করতে পারেন:\n" + d["action"])
    else:
        bullets = d.get("bullets") or []
        if bullets:
            parts.append("\n".join("• " + b for b in bullets))
        if d.get("details"):
            parts.append(d["details"])
    return "\n\n".join(parts) or d["headline"]


def build_article(d: dict, auto_status: str) -> dict:
    from google.cloud import firestore

    repo = os.environ["GITHUB_REPOSITORY"]
    branch = os.environ.get("GITHUB_REF_NAME", "main")
    status = d.get("status") if d.get("status") in STATUSES else "নিশ্চিত"
    summary = d.get("what") or d.get("details") or d.get("hook") or d["headline"]
    return {
        "title": clamp(d["headline"], 240),
        "summary": short(summary, 300),
        "body": clamp(body_text(d), 24000),
        "category": CATEGORY.get(d["category"], "tech"),
        "verificationStatus": status,
        "imageUrl": f"https://raw.githubusercontent.com/{repo}/{branch}/cards/{d['id']}.jpg",
        "origin": "auto",
        "autoStatus": auto_status,
        "sourceName": clamp(d["source"], 160) or "Unknown",
        "sourceUrl": clamp(d["url"], 1000),
        "sourceHash": d["id"],
        "fetchedAt": clamp(d["created_at"], 80),
        "correctionNote": "",
        "createdAt": firestore.SERVER_TIMESTAMP,
        "updatedAt": firestore.SERVER_TIMESTAMP,
    }


def main() -> None:
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT")
    if not raw:
        print("FIREBASE_SERVICE_ACCOUNT not set. Website sync skipped (nothing will be posted).")
        save_json(SYNCED_PATH, {"ids": []})
        return

    from google.cloud import firestore
    from google.oauth2 import service_account

    info = json.loads(raw)
    creds = service_account.Credentials.from_service_account_info(info)
    db = firestore.Client(project=info["project_id"], credentials=creds, database=DB_ID)

    auto = db.collection("settings").document("automation").get()
    publish = bool(auto.exists and (auto.to_dict() or {}).get("autoPublish"))
    if not publish:
        print("WARNING: autoPublish is OFF in the admin dashboard. New stories go to the review queue "
              "and will NOT be posted. Turn it ON to go fully automatic.")

    drafts = load_json(DRAFTS_PATH, {}).get("drafts", [])
    live: list[str] = []
    for d in drafts:
        if not is_fresh(d) or not os.path.exists(f"cards/{d['id']}.jpg"):
            continue
        try:
            ref = db.collection("articles").document(d["id"])
            snap = ref.get()
            if snap.exists:
                if (snap.to_dict() or {}).get("autoStatus") == "published":
                    live.append(d["id"])
                continue
            ref.set(build_article(d, "published" if publish else "draft"))
            print(f"Synced: {d['headline'][:50]} ({'published' if publish else 'draft'})")
            if publish:
                live.append(d["id"])
        except Exception as e:
            print(f"[SYNC ERROR] {d.get('id')}: {e}")

    save_json(SYNCED_PATH, {"ids": live})
    print(f"Live on website: {len(live)} stories")


if __name__ == "__main__":
    main()
