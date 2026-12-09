"""Posts new cards to a Facebook Page and Instagram (Graph API), then comments the BAAYAN website link.

Needs secrets: FB_PAGE_TOKEN, FB_PAGE_ID (Facebook) and IG_USER_ID (Instagram).
Facebook uses a PAGE access token (a user token is auto-swapped for the Page token).
Missing values = that platform is skipped safely.
Instagram caption says "link in bio" (bot also comments the link). Facebook caption contains the link directly; no FB comment unless FB_LINK_COMMENT=1.
"""
import os
import re
import time
from datetime import datetime, timezone

import requests

from common import DATA_DIR, DRAFTS_PATH, POSTED_PATH, QUESTIONS, load_json, now_iso, save_json

GRAPH = "https://graph.facebook.com/v21.0"  # used by Instagram only (unchanged)
FB_GRAPH = "https://graph.facebook.com/v25.0"  # used by Facebook Page publishing
SYNCED_PATH = f"{DATA_DIR}/synced.json"
SITE_URL = os.environ.get("SITE_URL", "https://baayan-omega.vercel.app").rstrip("/")
POSTS_PER_RUN = int(os.environ.get("POSTS_PER_RUN", "2"))
MAX_AGE_HOURS = 24
FB_MAX_FAILS = 3  # stop retrying Facebook for a story after this many failed runs (stops it blocking new posts)
# Day 6 distribution change: topic tags people actually browse, 5 per post (Instagram's limit), no brand tags.
TAGS = {"Tech": "#Tech #Technology #TechNews #BangladeshTech #প্রযুক্তি",
        "AI": "#AI #ArtificialIntelligence #AINews #এআই #BangladeshTech",
        "Business": "#Business #BusinessNews #Economy #BangladeshEconomy #অর্থনীতি",
        "Sports": "#Sports #SportsNews #খেলা #Bangladesh #SportsUpdate",
        "Jobs": "#Jobs #BangladeshJobs #চাকরি #Career #Hiring"}
KEYWORD_LINE = "বয়ান (BAAYAN): বাংলায় টেক, এআই, বিজনেস ও স্পোর্টসের খবর"  # plain words people search for


def site_link(d: dict) -> str:
    return f"{SITE_URL}/a/{d['id']}"


def caption(d: dict, platform: str = "ig") -> str:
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

    # Instagram: comment/caption URLs are never clickable, so point to the bio link.
    # Facebook: URLs in a post caption are clickable, so the link goes straight in the caption.
    link_line = f"পুরো খবর: {site_link(d)}" if platform == "fb" else "পুরো খবর: লিংক বায়োতে 🔗"
    tail = f"\n\n{link_line}\n{KEYWORD_LINE}\n\n{TAGS.get(d['category'], TAGS['Tech'])}"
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


# ---------------------------------------------------------------------------
# Facebook Page publishing (Pages Graph API, Page access token)
# Needs: pages_manage_posts, pages_read_engagement, pages_show_list.
# ---------------------------------------------------------------------------
_FB_CACHE: dict = {}


def _redact(text) -> str:
    """Remove any access token from text before it is printed to the Actions log."""
    text = str(text)
    for tok in (os.environ.get("FB_PAGE_TOKEN"), _FB_CACHE.get("token")):
        if tok:
            text = text.replace(tok, "***")
    return re.sub(r"access_token=[^&\s\"']+", "access_token=***", text)


def _fb_hint(err: dict) -> str:
    code, msg = err.get("code"), str(err.get("message", ""))
    if code == 200 and "publish_actions" in msg:
        return ("FB_PAGE_TOKEN is a USER token, not a PAGE token. The code now tries to swap it for the "
                "Page token automatically; if this still shows, the token owner is not an admin of the "
                "Page or lacks pages_show_list. Generate a Page token via GET /me/accounts.")
    if code == 190:
        return "Token invalid or expired (or the Facebook password/session changed). Generate a new Page token."
    if code in (10, 200):
        return "Missing permission. Token needs pages_manage_posts, pages_read_engagement and pages_show_list, and the token owner must have full control of the Page."
    if code == 100:
        return "Invalid parameter. Check FB_PAGE_ID is the Page ID (not a profile or app ID) and the image URL is public."
    if code == 368:
        return "Facebook temporarily blocked this action (spam/policy limit). Reduce POSTS_PER_RUN or wait."
    if code in (4, 17, 32, 613):
        return "Rate limit reached. It will retry on the next run."
    if code in (1, 2):
        return "Temporary Facebook-side error. It will retry on the next run."
    return ""


def fb_log_error(label: str, r=None, exc=None) -> None:
    """Print a Facebook failure with everything needed to identify it. Never prints tokens."""
    if exc is not None:
        print(f"[{label}] request failed: {type(exc).__name__}: {_redact(exc)}")
        return
    try:
        err = r.json().get("error") or {}
    except Exception:
        err = {}
    if err:
        print(f"[{label}] HTTP {r.status_code} code={err.get('code')} subcode={err.get('error_subcode')} "
              f"type={err.get('type')} fbtrace_id={err.get('fbtrace_id')}")
        print(f"[{label}] message: {_redact(err.get('message'))}")
        hint = _fb_hint(err)
        if hint:
            print(f"[{label}] hint: {hint}")
    else:
        print(f"[{label}] HTTP {r.status_code} body: {_redact(r.text[:500])}")


def _page_token_from_user_token(user_token: str, page_id: str) -> str | None:
    """If FB_PAGE_TOKEN is really a user token, look up the real Page token (needs pages_show_list)."""
    url, params = f"{FB_GRAPH}/me/accounts", {"fields": "id,name,access_token", "limit": 100,
                                              "access_token": user_token}
    for _ in range(5):  # follow pagination, bounded
        try:
            r = requests.get(url, params=params, timeout=30)
        except requests.RequestException as e:
            fb_log_error("FB token lookup", exc=e)
            return None
        if not r.ok:
            fb_log_error("FB token lookup", r)
            return None
        j = r.json()
        for page in j.get("data", []):
            if str(page.get("id")) == str(page_id) and page.get("access_token"):
                return page["access_token"]
        url, params = j.get("paging", {}).get("next"), None
        if not url:
            break
    print(f"[FB token lookup] Page {page_id} not found in /me/accounts. The token owner must be an admin "
          f"of that Page, and FB_PAGE_ID must be the Page ID.")
    return None


def fb_page_token() -> str:
    """Return a PAGE access token, checking once per run what kind of token FB_PAGE_TOKEN is."""
    if "token" in _FB_CACHE:
        return _FB_CACHE["token"]
    page_id, supplied = os.environ["FB_PAGE_ID"], os.environ["FB_PAGE_TOKEN"]
    token = supplied
    try:
        me = requests.get(f"{FB_GRAPH}/me", params={"fields": "id,name", "access_token": supplied}, timeout=30)
        if me.ok:
            info = me.json()
            if str(info.get("id")) == str(page_id):
                print(f"[FB] Token check OK: Page token for '{info.get('name')}' ({page_id}).")
            else:
                print(f"[FB WARNING] FB_PAGE_TOKEN belongs to '{info.get('name')}' (id {info.get('id')}), "
                      f"not Page {page_id}: it is a USER token. Fetching the Page token automatically.")
                resolved = _page_token_from_user_token(supplied, page_id)
                if resolved:
                    token = resolved
                    print("[FB] Using Page token resolved from /me/accounts.")
        else:
            fb_log_error("FB token check", me)
    except requests.RequestException as e:
        fb_log_error("FB token check", exc=e)
    _FB_CACHE["token"] = token
    return token


def comment_facebook(object_id: str, d: dict) -> None:
    if not object_id:
        return
    time.sleep(3)
    try:
        r = requests.post(f"{FB_GRAPH}/{object_id}/comments", data={
            "message": link_comment(d), "access_token": fb_page_token()}, timeout=60)
    except requests.RequestException as e:
        fb_log_error("FB COMMENT ERROR", exc=e)
        return
    if not r.ok:
        fb_log_error("FB COMMENT ERROR", r)


def post_facebook(d: dict, url: str) -> bool:
    try:
        r = requests.post(f"{FB_GRAPH}/{os.environ['FB_PAGE_ID']}/photos", data={
            "url": url, "caption": caption(d, "fb"), "access_token": fb_page_token()}, timeout=60)
    except requests.RequestException as e:
        fb_log_error("FB ERROR", exc=e)
        return False
    if not r.ok:
        fb_log_error("FB ERROR", r)
        return False
    try:
        j = r.json()
    except ValueError:
        j = {}
    post_id = j.get("post_id") or j.get("id")
    if not post_id:
        print(f"[FB WARNING] Photo accepted but no post id returned: {_redact(r.text[:300])}")
    if os.environ.get("FB_LINK_COMMENT") == "1":  # off by default: link is in the caption
        comment_facebook(post_id, d)
    print(f"[FB] Posted {post_id}")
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
        fb_pending = fb_on and "fb" not in p and p.get("fb_fail", 0) < FB_MAX_FAILS
        return fb_pending or (ig_on and "ig" not in p)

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
        if fb_on and "fb" not in rec and rec.get("fb_fail", 0) < FB_MAX_FAILS:
            if post_facebook(d, url):
                rec["fb"] = now_iso()
                rec.pop("fb_fail", None)
            else:
                rec["fb_fail"] = rec.get("fb_fail", 0) + 1
                print(f"[FB] Failed {rec['fb_fail']}/{FB_MAX_FAILS} for this story.")
        if ig_on and "ig" not in rec and post_instagram(d, url):
            rec["ig"] = now_iso()
        print(f"Posted: {d['headline'][:50]} -> {list(rec)}")

    # keep state file small
    ids = {d["id"] for d in drafts}
    save_json(POSTED_PATH, {k: v for k, v in posted.items() if k in ids})


if __name__ == "__main__":
    main()
