"""Builds the 1080x1920 Reel for the next episode that has a script: voice per scene, a branded frame per
scene (Playwright), then ffmpeg joins them with fades and a yellow progress bar.

Usage: python book_reel.py [ep_id]     Output: reels/book_<ep_id>.mp4
"""
import html
import os
import shutil
import subprocess
import sys
import tempfile

from playwright.sync_api import sync_playwright

from book_common import (BOOK, REELS_DIR, bn_num, cta, load_config, load_episodes, next_episode, now_iso,
                         save_episodes)
from card_generator import LOGO_FULL
from voice import duration, synth

W, H = 1080, 1920
PAD_AFTER = 0.45      # pause after each scene's voice, in seconds
MIN_SCENE = 2.4
FADE = 0.2

KIND_STYLE = {   # glow colour, small label above the text, headline font size
    "hook": ("#FFD23F", "", 100),
    "idea": ("#A78BFA", "", 88),
    "example": ("#22D3EE", "উদাহরণ", 84),
    "takeaway": ("#34D399", "করে দেখুন", 86),
    "quote": ("#FB923C", "বইয়ের লাইন", 56),
    "cta": ("#FFD23F", "", 88),
}

TEMPLATE = """<!DOCTYPE html>
<html lang="bn"><head><meta charset="UTF-8"><style>
@import url('https://fonts.googleapis.com/css2?family=Anek+Bangla:wght@800&family=Hind+Siliguri:wght@500;600&family=Space+Grotesk:wght@500;700&display=swap');
*{box-sizing:border-box;margin:0;padding:0}
body{width:1080px;height:1920px;background:#1B1464;color:#fff;font-family:'Hind Siliguri','Noto Sans Bengali','Lohit Bengali',sans-serif;position:relative;overflow:hidden;padding:240px 150px 380px 84px;display:flex;flex-direction:column}
.glow{position:absolute;right:-260px;top:-200px;width:780px;height:780px;border-radius:50%;background:%C%;opacity:.17}
.glow2{position:absolute;left:-240px;bottom:260px;width:480px;height:480px;border-radius:50%;background:#FFD23F;opacity:.06}
.top{display:flex;justify-content:space-between;align-items:center;position:relative;z-index:2;flex:none}
.tag{background:%C%;color:#0E0B2B;font-weight:600;font-size:34px;padding:6px 30px 8px;border-radius:99px;margin-right:-66px}
.mid{flex:1;min-height:0;display:flex;flex-direction:column;justify-content:center;gap:36px;position:relative;z-index:2;padding:30px 0}
.bar{width:96px;height:10px;border-radius:5px;background:#FFD23F;flex:none}
.label{font-size:38px;font-weight:600;color:%C%;letter-spacing:1px}
#txt{font-family:'Anek Bangla','Hind Siliguri','Noto Sans Bengali','Lohit Bengali',sans-serif;font-weight:800;font-size:%FS%px;line-height:1.25}
#txt.en{font-family:'Space Grotesk','Hind Siliguri',sans-serif;font-weight:500;line-height:1.35}
.qa{font-size:34px;font-weight:600;color:#CFCBFF}
.foot{position:absolute;left:84px;bottom:300px;z-index:2;font-size:30px;font-weight:500;color:#CFCBFF}
</style></head><body>
<div class="glow"></div><div class="glow2"></div>
<div class="top">%LOGO%<div class="tag">%TAG%</div></div>
<div class="mid"><div class="bar"></div>%LABEL%<div id="txt" class="%CLS%">%TXT%</div>%QA%</div>
<div class="foot">%FOOT%</div>
</body></html>"""

FIT_JS = """(min) => {
  const mid = document.querySelector('.mid'), t = document.getElementById('txt');
  const over = () => mid.scrollHeight > mid.clientHeight + 1;
  let s = parseFloat(getComputedStyle(t).fontSize);
  while (over() && s > min) { s -= 2; t.style.fontSize = s + 'px'; }
  return !over();
}"""


def build_scenes(ep: dict, cfg: dict) -> list[dict]:
    s = ep["script"]
    scenes = [dict(sc) for sc in s["scenes"]]
    if s.get("quote_en"):
        scenes.append({"kind": "quote", "voice": s["quote_bn"], "screen": s["quote_en"]})
    cv, cs = cta(cfg, ep["index"])
    scenes.append({"kind": "cta", "voice": cv, "screen": cs})
    return scenes


def scene_html(sc: dict, ep: dict) -> str:
    color, label, size = KIND_STYLE[sc["kind"]]
    is_quote = sc["kind"] == "quote"
    txt = html.escape(sc["screen"]).replace("\n", "<br>")
    if is_quote:
        txt = "“" + txt + "”"
    vals = {
        "%C%": color, "%FS%": str(size), "%LOGO%": LOGO_FULL,
        "%TAG%": html.escape(f"বইয়ের শিক্ষা · পর্ব {bn_num(ep['index'])}"),
        "%LABEL%": f'<div class="label">{html.escape(label)}</div>' if label else "",
        "%CLS%": "en" if is_quote else "", "%TXT%": txt,
        "%QA%": f'<div class="qa">— {html.escape(BOOK["author_en"])}</div>' if is_quote else "",
        "%FOOT%": html.escape(f"বই: {BOOK['title_en']} · {BOOK['author_en']}"),
    }
    out = TEMPLATE
    for k, v in vals.items():
        out = out.replace(k, v)
    return out


def render_frames(scenes: list[dict], ep: dict, folder: str) -> list[str]:
    paths = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        for i, sc in enumerate(scenes):
            page.set_content(scene_html(sc, ep), wait_until="load")
            try:
                page.evaluate("document.fonts.ready")
            except Exception:
                pass
            page.wait_for_timeout(500)
            fits = page.evaluate(FIT_JS, 40 if sc["kind"] == "quote" else 54)
            if not fits:
                print(f"[WARN] scene {i + 1} text is still too long at the smallest size")
            path = os.path.join(folder, f"scene{i + 1:02d}.png")
            page.screenshot(path=path, type="png")
            paths.append(path)
        browser.close()
    return paths


def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-600:]}")


def build_video(ep: dict, out_path: str) -> float:
    cfg = load_config()
    scenes = build_scenes(ep, cfg)
    work = tempfile.mkdtemp(prefix="book_")
    try:
        frames = render_frames(scenes, ep, work)
        seg_paths, total = [], 0.0
        for i, (sc, png) in enumerate(zip(scenes, frames)):
            audio = os.path.join(work, f"voice{i + 1:02d}.mp3")
            vd = synth(sc["voice"], audio, cfg["voice"], cfg["rate"])
            extra = 0.9 if sc["kind"] in ("cta", "quote") else PAD_AFTER
            dur = max(MIN_SCENE, vd + extra)
            seg = os.path.join(work, f"seg{i + 1:02d}.mp4")
            graph = (f"[0:v]format=yuv420p,fade=t=in:st=0:d={FADE},fade=t=out:st={dur - FADE:.2f}:d={FADE}[v];"
                     f"[1:a]aresample=44100,apad=whole_dur={dur:.2f}[a]")
            run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", "30", "-t", f"{dur:.2f}", "-i", png,
                 "-i", audio, "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}",
                 "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
                 "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", seg])
            seg_paths.append(seg)
            total += dur
            print(f"[REEL] scene {i + 1}/{len(scenes)} {sc['kind']}: voice {vd:.1f}s")
        listing = os.path.join(work, "list.txt")
        with open(listing, "w", encoding="utf-8") as f:
            for sp in seg_paths:
                f.write(f"file '{sp}'\n")
        joined = os.path.join(work, "joined.mp4")
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", joined])
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        # yellow progress bar slides in along the bottom edge; audio is re-encoded cleanly
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", joined, "-f", "lavfi", "-i",
             f"color=c=0xFFD23F:s={W}x14:r=30:d={total:.2f}",
             "-filter_complex", f"[0:v][1:v]overlay=x='-{W}+{W}*t/{total:.2f}':y={H - 60}:shortest=1[v]",
             "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
             "-r", "30", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-af", "aresample=async=1",
             "-movflags", "+faststart", out_path])
        return duration(out_path)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    forced = sys.argv[1] if len(sys.argv) > 1 else ""
    data = load_episodes()
    ep = next_episode(data, forced)
    if not ep:
        print("[DONE] Nothing to render.")
        return
    if not ep.get("script"):
        print(f"[ERROR] {ep['id']} has no script. Run book_writer.py first.")
        sys.exit(1)
    out = os.path.join(REELS_DIR, f"book_{ep['id']}.mp4")
    if os.path.exists(out) and not forced:
        print(f"[REEL] {out} already exists.")
        return
    try:
        secs = build_video(ep, out)
    except Exception as exc:
        print(f"[ERROR] Could not build the video for {ep['id']}: {exc}")
        sys.exit(1)
    if secs > 90:
        print(f"[WARN] The video is {secs:.0f}s. Reels over 90s may be rejected. Shorten the script.")
    ep["status"], ep["rendered_at"], ep["video_seconds"] = "rendered", now_iso(), round(secs, 1)
    save_episodes(data)
    print(f"[REEL] {out} built, {secs:.1f}s, {os.path.getsize(out) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
