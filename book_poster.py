"""Posts the rendered book Reel to Instagram and Facebook (Graph API), one episode per run.

Needs the same secrets as poster.py: FB_PAGE_TOKEN, FB_PAGE_ID (Facebook) and IG_USER_ID (Instagram).
Missing secrets = that platform is skipped. BOOK_DRY_RUN=1 = build only, post nothing.

Upload method: the video file is sent straight to Meta (resumable upload), so no public link is needed.
If Instagram refuses that, the file is pushed to a throw-away `reels` branch of this repo and Meta fetches it
from there (needs GITHUB_TOKEN + GITHUB_REPOSITORY, set by the workflow).
State is saved after every successful platform, so a re-run never posts the same Reel twice.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

import requests

from book_common import REELS_DIR, build_caption, load_episodes, now_iso, save_episodes
from poster import FB_GRAPH, GRAPH, _redact, fb_log_error, fb_page_token

MAX_FAILS = 3                 # after this many failed runs a platform is given up for that episode
MIN_HOURS_BETWEEN = float(os.environ.get("BOOK_MIN_HOURS", "10"))   # protects against a double trigger


def _hours_since_last_post(data: dict) -> float:
    last = None
    for ep in data.get("episodes", []):
        t = ep.get("posted_at")
        if t:
            dt = datetime.fromisoformat(t)
            last = dt if last is None or dt > last else last
    return 9999.0 if last is None else (datetime.now(timezone.utc) - last).total_seconds() / 3600


def _log_http(label: str, r: requests.Response) -> None:
    print(f"[{label}] HTTP {r.status_code}: {_redact(r.text[:400])}")


# ---------------------------------------------------------------------------
# Hosted-file fallback: a one-commit `reels` branch, force-pushed (never grows the repo history)
# ---------------------------------------------------------------------------
def publish_to_branch(path: str, name: str) -> str | None:
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    remote = os.environ.get("BOOK_GIT_REMOTE") or (f"https://x-access-token:{token}@github.com/{repo}.git" if repo and token else "")
    if not remote:
        print("[HOST] GITHUB_TOKEN / GITHUB_REPOSITORY missing, cannot host the file.")
        return None
    tmp = tempfile.mkdtemp(prefix="reels_branch_")
    try:
        def git(*args):
            r = subprocess.run(["git", *args], cwd=tmp, capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(_redact(r.stderr.replace(token or "x-none", "***"))[:300])
        git("init", "-q")
        git("config", "user.name", "baayan-bot")
        git("config", "user.email", "baayan-bot@users.noreply.github.com")
        shutil.copy(path, os.path.join(tmp, name))
        git("add", name)
        git("commit", "-q", "-m", f"reel {name}")
        git("push", "-q", "--force", remote, "HEAD:refs/heads/reels")
    except Exception as exc:
        print(f"[HOST] push failed: {exc}")
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    url = f"https://raw.githubusercontent.com/{repo}/reels/{name}"
    for _ in range(8):
        try:
            if requests.head(url, timeout=20).status_code == 200:
                return url
        except Exception:
            pass
        time.sleep(8)
    print(f"[HOST] file is not public yet: {url}")
    return None


# ---------------------------------------------------------------------------
# Instagram Reels
# ---------------------------------------------------------------------------
def _ig_wait(container_id: str, token: str) -> bool:
    for _ in range(45):                      # up to about 6 minutes
        time.sleep(8)
        try:
            r = requests.get(f"{GRAPH}/{container_id}", params={"fields": "status_code,status", "access_token": token}, timeout=40)
        except requests.RequestException as exc:
            print(f"[IG] status check failed: {_redact(exc)}")
            continue
        if not r.ok:
            _log_http("IG status", r)
            continue
        j = r.json()
        code = j.get("status_code")
        if code == "FINISHED":
            return True
        if code in ("ERROR", "EXPIRED"):
            print(f"[IG] processing failed: {code} {j.get('status')}")
            return False
    print("[IG] processing took too long")
    return False


def _ig_create_and_upload(path: str, caption: str, token: str, ig: str) -> str | None:
    size = os.path.getsize(path)
    r = requests.post(f"{GRAPH}/{ig}/media", data={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption, "share_to_feed": "true",
        "access_token": token}, timeout=60)
    if not r.ok:
        _log_http("IG create (resumable)", r)
        return None
    j = r.json()
    cid = j.get("id")
    uri = j.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{GRAPH.rsplit('/', 1)[-1]}/{cid}"
    with open(path, "rb") as f:
        up = requests.post(uri, headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size)},
                           data=f, timeout=900)
    if not up.ok:
        _log_http("IG upload", up)
        return None
    return cid


def _ig_create_from_url(url: str, caption: str, token: str, ig: str) -> str | None:
    r = requests.post(f"{GRAPH}/{ig}/media", data={
        "media_type": "REELS", "video_url": url, "caption": caption, "share_to_feed": "true",
        "access_token": token}, timeout=60)
    if not r.ok:
        _log_http("IG create (url)", r)
        return None
    return r.json().get("id")


def post_instagram(path: str, name: str, caption: str) -> bool:
    token, ig = os.environ["FB_PAGE_TOKEN"], os.environ["IG_USER_ID"]
    cid = None
    try:
        cid = _ig_create_and_upload(path, caption, token, ig)
        if cid and not _ig_wait(cid, token):
            cid = None
    except requests.RequestException as exc:
        print(f"[IG] direct upload failed: {_redact(exc)}")
        cid = None
    if not cid:
        print("[IG] direct upload did not work, trying the hosted-file route")
        url = publish_to_branch(path, name)
        if url:
            cid = _ig_create_from_url(url, caption, token, ig)
            if cid and not _ig_wait(cid, token):
                cid = None
    if not cid:
        return False
    for _ in range(4):
        p = requests.post(f"{GRAPH}/{ig}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=60)
        if p.ok:
            print(f"[IG] Posted reel {p.json().get('id')}")
            return True
        _log_http("IG publish", p)
        time.sleep(8)
    return False


# ---------------------------------------------------------------------------
# Facebook Page Reels (start -> upload bytes -> finish)
# ---------------------------------------------------------------------------
def post_facebook(path: str, caption: str) -> bool:
    page = os.environ["FB_PAGE_ID"]
    token = fb_page_token()
    size = os.path.getsize(path)
    try:
        s = requests.post(f"{FB_GRAPH}/{page}/video_reels", data={"upload_phase": "start", "access_token": token}, timeout=60)
        if not s.ok:
            fb_log_error("FB reel start", s)
            return False
        j = s.json()
        vid, upload_url = j.get("video_id"), j.get("upload_url") or f"https://rupload.facebook.com/video-upload/{FB_GRAPH.rsplit('/', 1)[-1]}/{j.get('video_id')}"
        with open(path, "rb") as f:
            up = requests.post(upload_url, headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size)},
                               data=f, timeout=900)
        if not up.ok:
            fb_log_error("FB reel upload", up)
            return False
        fin = requests.post(f"{FB_GRAPH}/{page}/video_reels", data={
            "upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED", "description": caption,
            "access_token": token}, timeout=120)
        if not fin.ok:
            fb_log_error("FB reel finish", fin)
            return False
        print(f"[FB] Posted reel {vid}")
        return True
    except requests.RequestException as exc:
        fb_log_error("FB reel", exc=exc)
        return False


# ---------------------------------------------------------------------------
def main() -> None:
    dry = os.environ.get("BOOK_DRY_RUN") == "1"
    fb_on = bool(os.environ.get("FB_PAGE_TOKEN") and os.environ.get("FB_PAGE_ID"))
    ig_on = bool(os.environ.get("FB_PAGE_TOKEN") and os.environ.get("IG_USER_ID"))
    data = load_episodes()
    eps = sorted(data.get("episodes", []), key=lambda e: e["index"])
    ep = next((e for e in eps if e.get("status") == "rendered" and e.get("script")), None)
    if not ep:
        print("[POST] No rendered episode waiting. Nothing to post.")
        return
    path = os.path.join(REELS_DIR, f"book_{ep['id']}.mp4")
    if not os.path.exists(path):
        print(f"[POST] {path} is missing. The video step did not run. Nothing posted.")
        sys.exit(1)
    caption = build_caption(ep)
    if dry:
        print(f"[DRY RUN] Would post {ep['id']} ({ep.get('video_seconds')}s) to "
              f"{'IG ' if ig_on else ''}{'FB' if fb_on else ''}. Caption:\n{caption}")
        return
    if not (fb_on or ig_on):
        print("[POST] No Facebook/Instagram secrets set. Posting skipped.")
        return
    hours = _hours_since_last_post(data)
    if hours < MIN_HOURS_BETWEEN:
        print(f"[POST] The last Reel went out {hours:.1f}h ago (minimum {MIN_HOURS_BETWEEN:.0f}h). Not posting twice in a row.")
        return

    posted, fail = ep.setdefault("posted", {}), ep.setdefault("fail", {})
    name = f"book_{ep['id']}.mp4"
    for plat, on, fn in (("ig", ig_on, lambda: post_instagram(path, name, caption)),
                         ("fb", fb_on, lambda: post_facebook(path, caption))):
        if not on or plat in posted or fail.get(plat, 0) >= MAX_FAILS:
            continue
        if fn():
            posted[plat] = now_iso()
            fail.pop(plat, None)
        else:
            fail[plat] = fail.get(plat, 0) + 1
            print(f"[{plat.upper()}] Failed {fail[plat]}/{MAX_FAILS} for {ep['id']}.")
        save_episodes(data)          # saved after each platform: a crash can never cause a double post
    done = all((not on) or (p in posted) or fail.get(p, 0) >= MAX_FAILS for p, on in (("ig", ig_on), ("fb", fb_on)))
    if done and posted:
        ep["status"], ep["posted_at"] = "posted", now_iso()
    elif done:
        ep["status"] = "skipped"
        print(f"[POST] {ep['id']} failed on every platform {MAX_FAILS} times, skipping it.")
    save_episodes(data)
    print(f"[POST] {ep['id']} -> posted: {list(posted)} failed: {fail}")
    if not posted and any(fail.values()):
        sys.exit(1)       # visible failure (GitHub sends you an email)


if __name__ == "__main__":
    main()
