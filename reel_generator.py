"""
BAAYAN reel_generator.py (v1)

Builds one 7-second vertical Reel (1080x1920 MP4) from the best recently
posted card. Not wired into the pipeline: it only creates files, it never posts.

Usage:
    python reel_generator.py            -> picks the best recent card automatically
    python reel_generator.py <card_id>  -> builds a Reel for that card id (testing)

Output:
    reels/<card_id>.mp4
    data/reels.json   (remembers which cards already have a Reel)

Needs ffmpeg (already installed on GitHub's ubuntu runners). No other packages.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

DATA_DIR = "data"
CARDS_DIR = "cards"
REELS_DIR = "reels"
DRAFTS_PATH = f"{DATA_DIR}/drafts.json"
POSTED_PATH = f"{DATA_DIR}/posted.json"
REELS_PATH = f"{DATA_DIR}/reels.json"

SECONDS = int(os.environ.get("REEL_SECONDS", "7"))
FPS = 30
LOOKBACK_HOURS = int(os.environ.get("REEL_LOOKBACK_HOURS", "30"))
MIN_SCORE = int(os.environ.get("REEL_MIN_SCORE", "8"))

INDIGO = "0x1B1464"
YELLOW = "0xFFD23F"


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


def build_reel(card_id):
    src = f"{CARDS_DIR}/{card_id}.jpg"
    if not os.path.exists(src):
        print(f"[ERROR] card image not found: {src}")
        return None

    os.makedirs(REELS_DIR, exist_ok=True)
    out = f"{REELS_DIR}/{card_id}.mp4"
    frames = SECONDS * FPS
    fade_out_start = SECONDS - 0.4

    # 1) slow zoom-in on the card (input is upscaled 2x first so the zoom is smooth)
    # 2) place it in the middle of a 1080x1920 indigo canvas
    # 3) fade in and out
    # 4) yellow progress bar slides across the bottom over the whole video
    graph = (
        f"[0:v]scale=2160:2700,"
        f"zoompan=z='1+0.08*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s=1080x1350:fps={FPS},"
        f"pad=1080:1920:0:285:color={INDIGO},"
        f"fade=t=in:st=0:d=0.4,fade=t=out:st={fade_out_start}:d=0.4[v0];"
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
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.exists(out):
        print("[ERROR] ffmpeg failed:")
        print(result.stderr[-1500:])
        return None
    return out


def main():
    forced = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    card_id = forced or pick_best_card()

    if not card_id:
        print("[SKIP] no eligible card (need a posted card from the last "
              f"{LOOKBACK_HOURS}h with score >= {MIN_SCORE} and no Reel yet)")
        return 0

    d = drafts_by_id().get(card_id, {})
    print(f"[REEL] card {card_id} | score={d.get('score')} | {d.get('headline', '')[:60]}")

    out = build_reel(card_id)
    if not out:
        return 1

    reeled = load_json(REELS_PATH, {})
    reeled[card_id] = {
        "path": out,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "seconds": SECONDS,
    }
    save_json(REELS_PATH, reeled)

    size_kb = os.path.getsize(out) // 1024
    print(f"[DONE] {out} ({size_kb} KB, {SECONDS}s, 1080x1920)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
