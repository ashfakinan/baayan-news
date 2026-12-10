"""
BAAYAN reel_generator.py (v2)

Builds one 7-second vertical Reel (1080x1920 MP4) from the best recently posted card.
The card builds up in 3 beats instead of just zooming:
    0.0s  logo + category + headline
    2.6s  + explainer line
    5.0s  + status, source and BAAYAN logo
A yellow progress bar runs along the bottom. Not wired into the pipeline: it only
creates files, it never posts.

Usage:
    python reel_generator.py            -> picks the best recent card automatically
    python reel_generator.py <card_id>  -> builds a Reel for that card id (testing)

Output:
    reels/<card_id>.mp4
    data/reels.json   (remembers which cards already have a Reel)

Needs: ffmpeg, and playwright + chromium (same as the card generator).
If the 3-beat render fails for any reason, it falls back to the v1 slow-zoom Reel,
so a Reel is still produced.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

DATA_DIR = "data"
CARDS_DIR = "cards"
REELS_DIR = "reels"
DRAFTS_PATH = f"{DATA_DIR}/drafts.json"
POSTED_PATH = f"{DATA_DIR}/posted.json"
REELS_PATH = f"{DATA_DIR}/reels.json"

SECONDS = 7
FPS = 30
FADE = 0.35          # crossfade between beats (seconds)
BEAT2_AT = 2.6       # explainer appears
BEAT3_AT = 5.0       # footer appears
CARD_TOP = 220       # card is placed 220px from the top (keeps the footer above Reels buttons)
LOOKBACK_HOURS = int(os.environ.get("REEL_LOOKBACK_HOURS", "30"))
MIN_SCORE = int(os.environ.get("REEL_MIN_SCORE", "8"))

INDIGO = "0x1B1464"
YELLOW = "0xFFD23F"

HIDE_BODY = "#bd{visibility:hidden !important}.bot{visibility:hidden !important}"
HIDE_FOOTER = ".bot{visibility:hidden !important}"


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def parse_time(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def drafts_by_id():
    raw = load_json(DRAFTS_PATH, {"drafts": []})
    items = raw["drafts"] if isinstance(raw, dict) else raw
    return {d["id"]: d for d in items if isinstance(d, dict) and "id" in d}


def last_posted_time(entry):
    """Latest post time across platforms for one posted.json entry."""
    times = [parse_time(v) for v in entry.values() if isinstance(v, str)]
    times = [t for t in times if t is not None]
    return max(times) if times else None


def pick_best_card():
    """Highest-score card posted within the lookback window, without a Reel yet."""
    drafts = drafts_by_id()
    posted = load_json(POSTED_PATH, {})
    reeled = load_json(REELS_PATH, {})
    cutoff = datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)

    candidates = []
    for card_id, entry in posted.items():
        d = drafts.get(card_id)
        when = last_posted_time(entry) if isinstance(entry, dict) else None
        if d is None or when is None or when < cutoff:
            continue
        if card_id in reeled:
            continue
        if not os.path.exists(f"{CARDS_DIR}/{card_id}.jpg"):
            continue
        score = d.get("score") or 0
        if score < MIN_SCORE:
            continue
        candidates.append((score, when, card_id))

    if not candidates:
        return None
    candidates.sort(reverse=True)  # best score first, newest first on ties
    return candidates[0][2]


def run_ffmpeg(cmd):
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print("[ERROR] ffmpeg failed:")
        print(result.stderr[-1500:])
        return False
    return True


def render_beats(draft, workdir):
    """Renders the card 3 times (headline only / + explainer / full) as PNG files."""
    from playwright.sync_api import sync_playwright
    from card_generator import FIT_JS, H, W, build_html

    paths = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        page.set_content(build_html(draft), wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(400)
        page.evaluate(FIT_JS)  # fit text first, while everything is visible

        for name, css in (("beat1", HIDE_BODY), ("beat2", HIDE_FOOTER), ("beat3", "")):
            style = page.add_style_tag(content=css) if css else None
            page.wait_for_timeout(120)
            path = os.path.join(workdir, f"{name}.png")
            page.screenshot(path=path, type="png")
            paths.append(path)
            if style is not None:
                page.evaluate("(el) => el.remove()", style)
        browser.close()
    return paths


def build_reel_beats(draft, out):
    workdir = tempfile.mkdtemp(prefix="reel_")
    try:
        frames = render_beats(draft, workdir)

        l1 = BEAT2_AT + FADE
        l2 = (BEAT3_AT - BEAT2_AT) + FADE
        l3 = SECONDS - BEAT3_AT
        o1 = BEAT2_AT
        o2 = BEAT3_AT
        fade_out_start = SECONDS - 0.4

        prep = f"fps={FPS},format=yuv420p"
        graph = (
            f"[0:v]{prep}[a];[1:v]{prep}[b];[2:v]{prep}[c];"
            f"[a][b]xfade=transition=fade:duration={FADE}:offset={o1}[ab];"
            f"[ab][c]xfade=transition=fade:duration={FADE}:offset={o2}[abc];"
            f"[abc]pad=1080:1920:0:{CARD_TOP}:color={INDIGO},"
            f"fade=t=in:st=0:d=0.4,fade=t=out:st={fade_out_start}:d=0.4[v0];"
            f"color=c={YELLOW}:s=1080x12:r={FPS}:d={SECONDS}[bar];"
            f"[v0][bar]overlay=x='-1080+1080*t/{SECONDS}':y=1860,format=yuv420p[v]"
        )
        cmd = ["ffmpeg", "-y", "-loglevel", "error"]
        for path, length in zip(frames, (l1, l2, l3)):
            cmd += ["-loop", "1", "-framerate", str(FPS), "-t", f"{length:.2f}", "-i", path]
        cmd += [
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-filter_complex", graph,
            "-map", "[v]", "-map", "3:a",
            "-t", str(SECONDS),
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "64k",
            "-movflags", "+faststart",
            out,
        ]
        return run_ffmpeg(cmd) and os.path.exists(out)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def build_reel_zoom(card_id, out):
    """v1 fallback: slow zoom on the finished card image."""
    src = f"{CARDS_DIR}/{card_id}.jpg"
    if not os.path.exists(src):
        print(f"[ERROR] card image not found: {src}")
        return False
    frames = SECONDS * FPS
    graph = (
        f"[0:v]scale=2160:2700,"
        f"zoompan=z='1+0.08*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s=1080x1350:fps={FPS},"
        f"pad=1080:1920:0:{CARD_TOP}:color={INDIGO},"
        f"fade=t=in:st=0:d=0.4,fade=t=out:st={SECONDS - 0.4}:d=0.4[v0];"
        f"color=c={YELLOW}:s=1080x12:r={FPS}:d={SECONDS}[bar];"
        f"[v0][bar]overlay=x='-1080+1080*t/{SECONDS}':y=1860,format=yuv420p[v]"
    )
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", src,
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-filter_complex", graph,
        "-map", "[v]", "-map", "1:a",
        "-t", str(SECONDS),
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "64k",
        "-movflags", "+faststart",
        out,
    ]
    return run_ffmpeg(cmd) and os.path.exists(out)


def build_reel(card_id, draft):
    os.makedirs(REELS_DIR, exist_ok=True)
    out = f"{REELS_DIR}/{card_id}.mp4"
    mode = "beats"
    ok = False
    if draft:
        try:
            ok = build_reel_beats(draft, out)
        except Exception as exc:  # any render problem -> fall back, never fail the run
            print(f"[WARN] 3-beat render failed ({exc}); using the zoom fallback")
    if not ok:
        mode = "zoom"
        ok = build_reel_zoom(card_id, out)
    return (out, mode) if ok else (None, None)


def main():
    forced = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    card_id = forced or pick_best_card()

    if not card_id:
        print("[SKIP] no eligible card (need a posted card from the last "
              f"{LOOKBACK_HOURS}h with score >= {MIN_SCORE} and no Reel yet)")
        return 0

    draft = drafts_by_id().get(card_id)
    print(f"[REEL] card {card_id} | score={(draft or {}).get('score')} | "
          f"{(draft or {}).get('headline', '')[:60]}")

    out, mode = build_reel(card_id, draft)
    if not out:
        return 1

    reeled = load_json(REELS_PATH, {})
    reeled[card_id] = {
        "path": out,
        "mode": mode,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "seconds": SECONDS,
    }
    save_json(REELS_PATH, reeled)

    size_kb = os.path.getsize(out) // 1024
    print(f"[DONE] {out} ({size_kb} KB, {SECONDS}s, 1080x1920, mode={mode})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
