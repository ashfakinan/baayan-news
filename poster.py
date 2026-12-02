"""Posts new cards to a Facebook Page and Instagram (Graph API), then comments the BAAYAN website link.

Needs secrets: FB_PAGE_TOKEN, FB_PAGE_ID (Facebook) and IG_USER_ID (Instagram).
Missing values = that platform is skipped safely.
Both platforms: caption says "link in comments", the bot posts the link as a comment.
"""
import os
import time
from datetime import datetime, timezone

import requests

from common import DATA_DIR, DRAFTS_PATH, POSTED_PATH, QUESTIONS, load_json, now_iso, save_json

GRAPH = "https://graph.facebook.com/v21.0"
SYNCED_PATH = f"{DATA_DIR}/synced.json"
SITE_URL = os.environ.get("SITE_URL", "https://baayan-omega.vercel.app").rstrip("/")
POSTS_PER_RUN = int(os.environ.get("POSTS_PER_RUN", "2"))
MAX_AGE_HOURS = 24
TAGS = {"Tech": "#টেক #Tech", "AI": "#এআই #AI", "Business": "#বিজনেস #Business",
        "Sports": "#স্পোর্টস #Sports", "Jobs": "#চাকরি #Jobs"}


def site_link(d: dict) -> str:
    return f"{SITE_URL}/a/{d['id']}"


def caption(d: dict) -> str:
    if d.get("what"):  # v2 drafts
        lines = [d["headline"], "", d["what"], ""]
        if d.get("why"):
            lines += ["কেন জানবেন:", d["why"], ""]
        if d.get("action"):
            lines += ["আপনি যা করতে পারেন:", d["action"], ""]
    else:  # old drafts
        answers = d.get("answers") or []
        qs = QUESTIONS.get(d["category"], QUESTIONS["Tech"])
        lines = [d.get("hook") or d["headline"], ""]
        for q, a in zip(qs, answers):
            lines += [q, a, ""]
    lines += [f"স্ট্যাটাস: {d.get('status', 'নিশ্চিত')}", f"সূত্র: {d['source']}"]
    head = "\n".join(lines).rstrip()

    tail = f"\n\nপুরো খবর: লিংক কমেন্টে 👇\n\n#BAAYAN #বয়ান {TAGS.get(d['category'], '')}"
    if len(head) + len(tail) > 2000:  # trim the body, never the hashtags
        head = head[: 2000 - len(tail) - 1].rstrip() + "…"
    return head + tail


def image_url(d: dict) -> str:
    repo = os.environ["GITHUB_REPOSITORY"]
    branch = os.environ.get("GITHUB_REF_NAME", "main")
    return f"https://raw.githubusercontent.com/{repo}/{branch}/cards/{d['id']}.jpg"


def wait_for_image(url: str) -> bool:
    for _ in range(8):
        try:
            if requests.head(url, timeout=15).status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(10)
    return False


def link_comment(d: dict) -> str:
    return f"পুরো খবর পড়ুন: {site_link(d)}"


def comment_facebook(object_id: str, d: dict) -> None:
    if not object_id:
        return
    time.sleep(3)
    r = requests.post(f"{GRAPH}/{object_id}/comments", data={
        "message": link_comment(d), "access_token": os.environ["FB_PAGE_TOKEN"]}, timeout=60)
    if not r.ok:
        print(f"[FB COMMENT ERROR] {r.status_code} {r.text[:300]}")


def post_facebook(d: dict, url: str) -> bool:
    r = requests.post(f"{GRAPH}/{os.environ['FB_PAGE_ID']}/photos", data={
        "url": url, "caption": caption(d), "access_token": os.environ["FB_PAGE_TOKEN"]}, timeout=60)
    if not r.ok:
        print(f"[FB ERROR] {r.status_code} {r.text[:300]}")
        return False
    j = r.json()
    comment_facebook(j.get("post_id") or j.get("id"), d)
    return True


def comment_instagram(media_id: str, d: dict) -> None:
    if not media_id:
        return
    time.sleep(5)
    r = requests.post(f"{GRAPH}/{media_id}/comments", data={
        "message": link_comment(d), "access_token": os.environ["FB_PAGE_TOKEN"]}, timeout=60)
    if not r.ok:
        print(f"[IG COMMENT ERROR] {r.status_code} {r.text[:300]}")


def post_instagram(d: dict, url: str) -> bool:
    token, ig = os.environ["FB_PAGE_TOKEN"], os.environ["IG_USER_ID"]
    r = requests.post(f"{GRAPH}/{ig}/media", data={
        "image_url": url, "caption": caption(d), "access_token": token}, timeout=60)
    if not r.ok:
        print(f"[IG ERROR create] {r.status_code} {r.text[:300]}")
        return False
    creation_id = r.json().get("id")
    for _ in range(4):
        time.sleep(6)
        p = requests.post(f"{GRAPH}/{ig}/media_publish", data={
            "creation_id": creation_id, "access_token": token}, timeout=60)
        if p.ok:
            comment_instagram(p.json().get("id"), d)
            return True
        print(f"[IG publish retry] {p.status_code} {p.text[:200]}")
    return False


def is_fresh(d: dict) -> bool:
    try:
        created = datetime.fromisoformat(d["created_at"])
        return (datetime.now(timezone.utc) - created).total_seconds() < MAX_AGE_HOURS * 3600
    except Exception:
        return False


def pick(pending: list[dict]) -> list[dict]:
    """Round-robin across categories so the feed stays varied."""
    by_cat: dict[str, list[dict]] = {}
    for d in sorted(pending, key=lambda x: (x.get("score", 0), x["created_at"]), reverse=True):
        by_cat.setdefault(d["category"], []).append(d)
    out: list[dict] = []
    while by_cat and len(out) < POSTS_PER_RUN:
        for cat in list(by_cat):
            if len(out) >= POSTS_PER_RUN:
                break
            out.append(by_cat[cat].pop(0))
            if not by_cat[cat]:
                del by_cat[cat]
    return out


def main() -> None:
    fb_on = bool(os.environ.get("FB_PAGE_TOKEN") and os.environ.get("FB_PAGE_ID"))
    ig_on = bool(os.environ.get("FB_PAGE_TOKEN") and os.environ.get("IG_USER_ID"))
    if not (fb_on or ig_on):
        print("No Facebook/Instagram secrets set. Posting skipped.")
        return

    require_site = os.environ.get("REQUIRE_SITE") == "1"
    live_ids = set(load_json(SYNCED_PATH, {}).get("ids", []))
    drafts = load_json(DRAFTS_PATH, {}).get("drafts", [])
    posted = load_json(POSTED_PATH, {})

    def pending_for(d):
        p = posted.get(d["id"], {})
        return (fb_on and "fb" not in p) or (ig_on and "ig" not in p)

    pending = [d for d in drafts if pending_for(d) and is_fresh(d)
               and os.path.exists(f"cards/{d['id']}.jpg")
               and (not require_site or d["id"] in live_ids)]
    if require_site and not live_ids:
        print("No stories are live on the website yet. Check the sync step output / autoPublish toggle.")

    for d in pick(pending):
        url = image_url(d)
        if not wait_for_image(url):
            print(f"[SKIP] Image not public yet: {url}")
            continue
        rec = posted.setdefault(d["id"], {})
        if fb_on and "fb" not in rec and post_facebook(d, url):
            rec["fb"] = now_iso()
        if ig_on and "ig" not in rec and post_instagram(d, url):
            rec["ig"] = now_iso()
        print(f"Posted: {d['headline'][:50]} -> {list(rec)}")

    # keep state file small
    ids = {d["id"] for d in drafts}
    save_json(POSTED_PATH, {k: v for k, v in posted.items() if k in ids})


if __name__ == "__main__":
    main()
