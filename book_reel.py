"""Builds the 1080x1920 Reel for the next episode that has a script.

Style C (mix):
  - hook, quote, cta  -> animated CARD: slides in, slow zoom, spoken words light up, keyword stays highlighted
  - idea, example, takeaway -> KINETIC text: each word pops in exactly when it is spoken, active word is yellow
  - moving background (drifting glow, rings, particles) and a yellow progress bar on every scene

The text on screen is the SAME text the voice reads. Word timing comes from the real audio of each scene
(ffmpeg silence detection snaps sentence starts to the real pauses; words are spread by length inside each sentence).

Usage: python book_reel.py [ep_id]     Output: reels/book_<ep_id>.mp4
"""
import html
import json
import math
import os
import re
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
FPS = 30
MIN_SCENE = 2.4
FADE = 0.15
JPEG_QUALITY = 90

# kind: (glow colour, small label above the text, font size, min font size, max words per screen, style, reserve px)
KIND_STYLE = {
    "hook": ("#FFD23F", "", 104, 56, 8, "card", 0),
    "idea": ("#A78BFA", "", 88, 54, 10, "kin", 0),
    "example": ("#22D3EE", "উদাহরণ", 84, 54, 10, "kin", 0),
    "takeaway": ("#34D399", "করে দেখুন", 86, 54, 10, "kin", 0),
    "quote": ("#FB923C", "বইয়ের লাইন", 72, 44, 9, "card", 230),
    "cta": ("#FFD23F", "", 86, 46, 9, "card", 250),
}
END_PAD = {"cta": 1.2, "quote": 0.9, "hook": 0.5}
DEFAULT_PAD = 0.45

TEMPLATE = """<!DOCTYPE html>
<html lang="bn"><head><meta charset="UTF-8"><style>
@import url('https://fonts.googleapis.com/css2?family=Anek+Bangla:wght@800&family=Hind+Siliguri:wght@500;600&family=Space+Grotesk:wght@500;700&display=swap');
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:1080px;height:1920px;overflow:hidden}
body{--c:#FFD23F;background:#1B1464;color:#fff;font-family:'Hind Siliguri','Noto Sans Bengali','Lohit Bengali',sans-serif;position:relative}
.bg{position:absolute;left:0;top:0;width:1080px;height:1920px;overflow:hidden}
.blob{position:absolute;border-radius:50%}
#b1{width:820px;height:820px;right:-300px;top:-220px;background:var(--c);opacity:.17}
#b2{width:520px;height:520px;left:-260px;bottom:260px;background:#FFD23F;opacity:.07}
#b3{width:380px;height:380px;right:-130px;bottom:560px;background:#A78BFA;opacity:.13}
.ring{position:absolute;border-radius:50%;border:6px solid var(--c);opacity:.22}
#r1{width:300px;height:300px;left:-90px;top:640px}
#r2{width:180px;height:180px;right:60px;top:1500px}
.sq{position:absolute;width:70px;height:70px;border:6px solid #FFD23F;opacity:.22;border-radius:14px;right:150px;top:560px}
.dot{position:absolute;border-radius:50%;background:#fff}
.top{position:absolute;left:84px;right:84px;top:240px;display:flex;justify-content:space-between;align-items:center;z-index:5}
.tag{background:var(--c);color:#0E0B2B;font-weight:600;font-size:34px;padding:6px 30px 8px;border-radius:99px}
.track{position:absolute;left:0;top:206px;width:1080px;height:8px;background:rgba(255,255,255,.12);z-index:5}
#prog{position:absolute;left:0;top:206px;height:8px;width:0;background:#FFD23F;border-radius:0 4px 4px 0;z-index:6}
.foot{position:absolute;left:84px;bottom:300px;z-index:5;font-size:30px;font-weight:500;color:#CFCBFF}
#stage{position:absolute;left:84px;right:150px;top:350px;bottom:380px;z-index:4}
#stage.card{left:60px;right:60px;top:455px;bottom:auto;height:980px;border-radius:56px;background:rgba(255,255,255,.07);border:2px solid rgba(255,255,255,.16);box-shadow:0 30px 80px rgba(8,5,40,.45)}
.page{position:absolute;left:0;top:0;right:0;bottom:0;display:flex;flex-direction:column;justify-content:center;opacity:0}
.card .page{left:64px;right:64px;top:80px;bottom:80px;text-align:center;align-items:center}
.inner{width:100%}
.bar{width:96px;height:10px;border-radius:5px;background:#FFD23F;margin-bottom:30px}
.label{font-size:38px;font-weight:600;color:var(--c);letter-spacing:1px;margin-bottom:30px}
.card .label{margin-bottom:34px}
.txt{font-family:'Anek Bangla','Hind Siliguri','Noto Sans Bengali','Lohit Bengali',sans-serif;font-weight:800;line-height:1.28}
.w{display:inline-block;will-change:transform,opacity}
.w.kw{background:linear-gradient(transparent 68%,rgba(255,210,63,.38) 68%)}
.qm{position:absolute;left:40px;top:-30px;font-family:'Anek Bangla',serif;font-weight:800;font-size:320px;line-height:1;color:var(--c);opacity:.32;display:none}
.card.hasqm .qm{display:block}
#sub{position:absolute;left:64px;right:64px;bottom:56px;text-align:center;opacity:0;display:none}
#sub.on{display:block}
.subq{font-family:'Space Grotesk','Hind Siliguri',sans-serif;font-weight:500;font-size:38px;line-height:1.35;color:#E6E3FF}
.subs{font-size:32px;font-weight:600;color:var(--c);margin-top:14px}
.pill{display:inline-block;background:#FFD23F;color:#0E0B2B;font-weight:600;font-size:44px;line-height:1.35;padding:20px 44px 24px;border-radius:44px}
.probe{position:absolute;opacity:0;left:0;top:0;font-size:10px}
</style></head><body>
<div class="bg">
<div id="b1" class="blob"></div><div id="b2" class="blob"></div><div id="b3" class="blob"></div>
<div id="r1" class="ring"></div><div id="r2" class="ring"></div><div id="sq" class="sq"></div>
<div id="dots"></div>
</div>
<div class="top">__LOGO__<div class="tag">__TAG__</div></div>
<div class="track"></div><div id="prog"></div>
<div id="stage"><div class="qm">“</div><div id="host"></div><div id="sub"></div></div>
<div class="foot">__FOOT__</div>
<div class="probe"><span style="font-family:'Anek Bangla';font-weight:800">বয়ান</span><span style="font-family:'Hind Siliguri';font-weight:500">বয়ান</span><span style="font-family:'Hind Siliguri';font-weight:600">বয়ান</span><span style="font-family:'Space Grotesk';font-weight:500">Ab</span><span style="font-family:'Space Grotesk';font-weight:700">Ab</span></div>
<script>
const YEL = '#FFD23F';
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const easeOutCubic = x => 1 - Math.pow(1 - x, 3);
const easeOutBack = x => { const c1 = 1.9, c3 = c1 + 1; return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2); };
let D = null, pages = [];
const stage = document.getElementById('stage');
const host = document.getElementById('host');
const sub = document.getElementById('sub');
const dotsBox = document.getElementById('dots');
const dots = [];
for (let i = 0; i < 16; i++) {
  const el = document.createElement('div');
  el.className = 'dot';
  const size = 6 + (i * 7) % 9;
  el.style.width = el.style.height = size + 'px';
  dotsBox.appendChild(el);
  dots.push({ el, x: (i * 137) % 1040 + 20, y0: (i * 211) % 1920, sp: 22 + (i * 13) % 40, ph: i * 0.9, op: 0.07 + (i % 4) * 0.035 });
}

function load(data) {
  D = data;
  document.body.style.setProperty('--c', D.color);
  host.innerHTML = '';
  pages = [];
  stage.className = D.mode === 'card' ? 'card' + (D.qm ? ' hasqm' : '') : '';
  stage.querySelector('.qm').style.display = '';
  D.pages.forEach(pg => {
    const el = document.createElement('div'); el.className = 'page';
    const inner = document.createElement('div'); inner.className = 'inner';
    if (D.mode === 'kin') {
      const bar = document.createElement('div'); bar.className = 'bar'; inner.appendChild(bar);
    }
    if (D.label) {
      const lb = document.createElement('div'); lb.className = 'label'; lb.textContent = D.label; inner.appendChild(lb);
    }
    const tx = document.createElement('div'); tx.className = 'txt'; tx.style.fontSize = D.size + 'px';
    const spans = pg.words.map((w, j) => {
      const s = document.createElement('span'); s.className = 'w'; s.textContent = w.t;
      tx.appendChild(s); tx.appendChild(document.createTextNode(' '));
      return s;
    });
    inner.appendChild(tx); el.appendChild(inner); host.appendChild(el);
    pages.push({ el, inner, tx, spans, words: pg.words, kw: pg.kw });
  });
  if (D.sub) {
    sub.className = 'on';
    sub.innerHTML = D.sub.kind === 'quote'
      ? '<div class="subq">' + D.sub.html + '</div><div class="subs">— ' + D.sub.by + '</div>'
      : '<div class="pill">' + D.sub.html + '</div>';
  } else { sub.className = ''; sub.innerHTML = ''; }
  setT(0, D.off);
}

function fit() {
  let ok = true;
  const avail = stage.clientHeight - (D.mode === 'card' ? 160 : 0) - (D.reserve || 0);
  pages.forEach(p => {
    p.el.style.opacity = 0;
    let s = D.size;
    p.tx.style.fontSize = s + 'px';
    while (p.inner.offsetHeight > avail && s > D.min) { s -= 2; p.tx.style.fontSize = s + 'px'; }
    if (p.inner.offsetHeight > avail) ok = false;
  });
  if (D.mode === 'card' && D.reserve) {
    pages.forEach(p => { p.el.style.bottom = (80 + D.reserve) + 'px'; });
  }
  return ok;
}

function setT(t, g) {
  // ---- moving background (uses global time so it flows from scene to scene)
  document.getElementById('b1').style.transform = 'translate(' + (Math.sin(g * 0.35) * 50) + 'px,' + (Math.cos(g * 0.3) * 60) + 'px) scale(' + (1 + 0.06 * Math.sin(g * 0.5)) + ')';
  document.getElementById('b2').style.transform = 'translate(' + (Math.cos(g * 0.28) * 70) + 'px,' + (Math.sin(g * 0.33) * 50) + 'px)';
  document.getElementById('b3').style.transform = 'translate(' + (Math.sin(g * 0.42 + 1) * 40) + 'px,' + (Math.cos(g * 0.37) * 70) + 'px)';
  document.getElementById('r1').style.transform = 'translate(' + (Math.sin(g * 0.5) * 30) + 'px,' + (Math.cos(g * 0.45) * 40) + 'px) scale(' + (1 + 0.1 * Math.sin(g * 1.1)) + ')';
  document.getElementById('r2').style.transform = 'translate(' + (Math.cos(g * 0.6) * 30) + 'px,' + (Math.sin(g * 0.5) * 30) + 'px) scale(' + (1 + 0.12 * Math.sin(g * 1.3 + 1)) + ')';
  document.getElementById('sq').style.transform = 'rotate(' + (g * 24) + 'deg)';
  dots.forEach(d => {
    const y = 1920 - ((d.y0 + g * d.sp) % 2020) + 50;
    d.el.style.transform = 'translate(' + (d.x + Math.sin(g * 0.4 + d.ph) * 30) + 'px,' + y + 'px)';
    d.el.style.opacity = d.op;
  });
  document.getElementById('prog').style.width = (1080 * clamp(g / D.total)) + 'px';

  // ---- card entrance + slow zoom
  if (D.mode === 'card') {
    const e = easeOutCubic(clamp(t / 0.55));
    const zoom = 1 + 0.035 * clamp(t / D.dur);
    stage.style.opacity = e;
    stage.style.transform = 'translateY(' + ((1 - e) * 90) + 'px) scale(' + ((0.93 + 0.07 * e) * zoom) + ')';
  } else {
    stage.style.opacity = 1;
    stage.style.transform = 'none';
  }

  // ---- pages and words
  pages.forEach((p, i) => {
    const vs = i === 0 ? 0 : p.words[0].s - 0.2;
    const ve = i === pages.length - 1 ? 1e9 : pages[i + 1].words[0].s - 0.2;
    if (t < vs || t >= ve) { p.el.style.opacity = 0; return; }
    const a = clamp((t - vs) / (i === 0 ? 0.3 : 0.2));
    p.el.style.opacity = a;
    p.el.style.transform = 'translateY(' + ((1 - a) * 26) + 'px)';
    p.words.forEach((w, j) => {
      const el = p.spans[j];
      let op, sc, ty, col, kw = false;
      if (t < w.s) {
        op = 0.2; sc = 1; ty = 0; col = '#fff';
      } else {
        const u = clamp((t - w.s) / 0.26);
        const e = easeOutBack(u);
        const active = t < w.e;
        op = 0.2 + 0.8 * clamp(u * 2.2);
        sc = 0.8 + 0.2 * e + (active ? 0.05 : 0);
        ty = (1 - e) * 24;
        col = active ? YEL : '#fff';
        if (D.mode === 'card' && j === p.kw) { col = YEL; kw = true; }
      }
      el.style.opacity = op;
      el.style.transform = 'translateY(' + ty + 'px) scale(' + sc + ')';
      el.style.color = col;
      el.style.textShadow = (col === YEL && t >= w.s && t < w.e) ? '0 0 30px rgba(255,210,63,.45)' : 'none';
      el.className = 'w' + (kw ? ' kw' : '');
    });
  });

  // ---- sub block (English quote or call to action)
  if (D.sub) {
    const a = clamp((t - D.sub.at) / 0.45);
    sub.style.opacity = a;
    const pulse = D.sub.kind === 'cta' ? 1 + 0.025 * Math.sin(t * 5) : 1;
    sub.style.transform = 'translateY(' + ((1 - easeOutCubic(a)) * 30) + 'px) scale(' + pulse + ')';
  }
}
</script></body></html>"""


# ---------------------------------------------------------------------------
# Scenes
# ---------------------------------------------------------------------------
def build_scenes(ep: dict, cfg: dict) -> list[dict]:
    s = ep["script"]
    scenes = [dict(sc) for sc in s["scenes"]]
    if s.get("quote_en"):
        scenes.append({"kind": "quote", "voice": s["quote_bn"], "screen": s["quote_en"]})
    cv, cs = cta(cfg, ep["index"])
    scenes.append({"kind": "cta", "voice": cv, "screen": cs})
    return scenes


# ---------------------------------------------------------------------------
# Word timing from the real audio
# ---------------------------------------------------------------------------
_STRIP = "।?!.,;:—-–\"'“”‘’()[]…"


def sentences(text: str) -> list[str]:
    t = re.sub(r"\s+", " ", text.replace("\n", " ")).strip()
    parts = re.split(r"(?<=[।?!])\s+|(?<=\.)\s+", t)
    return [p for p in parts if p]


def word_weight(w: str) -> float:
    return max(1, len(w.strip(_STRIP))) + 1.5


def pause_weight(w: str) -> float:
    if w[-1] in "।?!.…":
        return 5.0
    if w[-1] in ",;:—":
        return 2.5
    return 0.0


def find_silences(path: str, dur: float) -> list[tuple[float, float]]:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af",
                        "silencedetect=noise=-32dB:d=0.12", "-f", "null", "-"],
                       capture_output=True, text=True)
    starts = [max(0.0, float(x)) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", r.stderr)]
    out = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else dur
        if e > s:
            out.append((s, e))
    return out


def speech_span(sil: list, dur: float) -> tuple[float, float, list]:
    s0, s1 = 0.0, dur
    if sil and sil[0][0] <= 0.06:
        s0 = sil[0][1]
    if sil and sil[-1][1] >= dur - 0.08 and sil[-1][0] > s0 + 0.3:
        s1 = sil[-1][0]
    if s1 - s0 < 0.5:
        s0, s1 = 0.0, dur
    inner = [(a, b) for a, b in sil if a > s0 + 0.05 and b < s1 - 0.05]
    return s0, s1, inner


def time_words(text: str, audio_path: str, vd: float) -> list[dict]:
    """[{t, s, e, sent}] with start/end second of every word inside the scene audio."""
    sents = sentences(text)
    toks = [[w for w in s.split(" ") if w] for s in sents]
    sil = find_silences(audio_path, vd)
    s0, s1, pauses = speech_span(sil, vd)
    span = s1 - s0

    def sent_weight(ws):
        return sum(word_weight(w) + pause_weight(w) for w in ws)

    total = sum(sent_weight(ws) for ws in toks) or 1.0
    # estimated time of every sentence boundary, then snap it to a real pause if one is close
    snapped: dict[int, tuple[float, float]] = {}
    cum, last_idx, last_center = 0.0, -1, -1.0
    for k in range(len(toks) - 1):
        cum += sent_weight(toks[k])
        est = s0 + span * (cum - pause_weight(toks[k][-1]) / 2) / total
        best, best_d = None, 0.9
        for pi, (a, b) in enumerate(pauses):
            c = (a + b) / 2
            if pi > last_idx and c > last_center and abs(c - est) < best_d:
                best, best_d = pi, abs(c - est)
        if best is not None:
            snapped[k] = pauses[best]
            last_idx, last_center = best, sum(pauses[best]) / 2
    # groups of sentences between snapped pauses
    groups, cur = [], []
    for k in range(len(toks)):
        cur.append(k)
        if k in snapped or k == len(toks) - 1:
            groups.append(cur)
            cur = []
    words: list[dict] = []
    for gi, grp in enumerate(groups):
        gs = s0 if gi == 0 else snapped[groups[gi - 1][-1]][1]
        ge = s1 if gi == len(groups) - 1 else snapped[grp[-1]][0]
        if ge - gs < 0.2:
            ge = gs + 0.2
        flat = [(w, k) for k in grp for w in toks[k]]
        gw = sum(word_weight(w) + pause_weight(w) for w, _ in flat) or 1.0
        run = 0.0
        for w, k in flat:
            st = gs + (ge - gs) * run / gw
            words.append({"t": w, "s": st, "sent": k})
            run += word_weight(w) + pause_weight(w)
    for i, w in enumerate(words):
        w["e"] = words[i + 1]["s"] if i + 1 < len(words) else min(vd, s1) + 0.35
        if w["e"] <= w["s"]:
            w["e"] = w["s"] + 0.15
    return words


def make_pages(words: list[dict], maxw: int) -> list[list[dict]]:
    by_sent: dict[int, list[dict]] = {}
    for w in words:
        by_sent.setdefault(w["sent"], []).append(w)
    pages: list[list[dict]] = []
    for k in sorted(by_sent):
        ws = by_sent[k]
        n = len(ws)
        parts = math.ceil(n / maxw)
        size = math.ceil(n / parts)
        i = 0
        while i < n:
            j = min(n, i + size)
            if j < n:
                for c in range(j, max(i + 2, j - 3), -1):
                    if ws[c - 1]["t"][-1] in ",;:":
                        j = c
                        break
            pages.append(ws[i:j])
            i = j
    out: list[list[dict]] = []
    for p in pages:
        if out and len(p) <= 2 and len(out[-1]) + len(p) <= maxw + 2:
            out[-1] = out[-1] + p
        else:
            out.append(p)
    return out


def esc_lines(text: str) -> str:
    return html.escape(text).replace("\n", "<br>")


def scene_data(sc: dict, words: list[dict], dur: float, offset: float, total: float) -> dict:
    color, label, size, smin, maxw, mode, reserve = KIND_STYLE[sc["kind"]]
    pages = []
    for pg in make_pages(words, maxw):
        lens = [len(w["t"].strip(_STRIP)) for w in pg]
        cand = [i for i, n in enumerate(lens) if n >= 3] or list(range(len(pg)))
        kw = max(cand, key=lambda i: lens[i])
        pages.append({"words": [{"t": w["t"], "s": round(w["s"], 3), "e": round(w["e"], 3)} for w in pg], "kw": kw})
    first = words[0]["s"] if words else 0.0
    sub = None
    if sc["kind"] == "quote":
        sub = {"kind": "quote", "html": esc_lines(sc["screen"]), "by": html.escape(BOOK["author_en"]),
               "at": max(0.6, first + 0.4)}
    elif sc["kind"] == "cta":
        sub = {"kind": "cta", "html": esc_lines(sc["screen"]), "at": max(0.6, first + 0.5)}
    return {"mode": mode, "color": color, "label": label, "size": size, "min": smin, "reserve": reserve,
            "qm": sc["kind"] == "quote", "pages": pages, "sub": sub, "dur": round(dur, 3),
            "off": round(offset, 3), "total": round(total, 3)}


def page_html(ep: dict) -> str:
    vals = {
        "__LOGO__": LOGO_FULL,
        "__TAG__": html.escape(f"বইয়ের শিক্ষা · পর্ব {bn_num(ep['index'])}"),
        "__FOOT__": html.escape(f"বই: {BOOK['title_en']} · {BOOK['author_en']}"),
    }
    out = TEMPLATE
    for k, v in vals.items():
        out = out.replace(k, v)
    return out


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-600:]}")


def render_scene(page, data: dict, folder: str) -> int:
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    page.evaluate(f"load({payload})")
    try:
        page.evaluate("document.fonts.ready")
    except Exception:
        pass
    page.wait_for_timeout(700)
    ok = page.evaluate("fit()")
    if not ok:
        print("[WARN] some text is still too long at the smallest size in this scene")
    n = max(1, int(round(data["dur"] * FPS)))
    for k in range(n):
        t = k / FPS
        page.evaluate("([t, g]) => setT(t, g)", [t, data["off"] + t])
        page.screenshot(path=os.path.join(folder, f"f{k:05d}.jpg"), type="jpeg", quality=JPEG_QUALITY)
    return n


def build_video(ep: dict, out_path: str) -> float:
    cfg = load_config()
    scenes = build_scenes(ep, cfg)
    work = tempfile.mkdtemp(prefix="book_")
    try:
        # 1) voice for every scene first, so the real lengths are known
        info = []
        for i, sc in enumerate(scenes):
            audio = os.path.join(work, f"voice{i + 1:02d}.mp3")
            vd = synth(sc["voice"], audio, cfg["voice"], cfg["rate"])
            words = time_words(sc["voice"], audio, vd)
            dur = max(MIN_SCENE, vd + END_PAD.get(sc["kind"], DEFAULT_PAD))
            info.append({"audio": audio, "vd": vd, "words": words, "dur": dur})
            print(f"[REEL] voice {i + 1}/{len(scenes)} {sc['kind']}: {vd:.1f}s, {len(words)} words")
        total = sum(x["dur"] for x in info)

        # 2) animated frames per scene, encoded with that scene's audio
        seg_paths, offset = [], 0.0
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": W, "height": H})
            page.set_content(page_html(ep), wait_until="load")
            for i, (sc, x) in enumerate(zip(scenes, info)):
                folder = os.path.join(work, f"frames{i + 1:02d}")
                os.makedirs(folder)
                data = scene_data(sc, x["words"], x["dur"], offset, total)
                n = render_scene(page, data, folder)
                dur = x["dur"]
                seg = os.path.join(work, f"seg{i + 1:02d}.mp4")
                graph = (f"[0:v]format=yuv420p,fade=t=in:st=0:d={FADE},fade=t=out:st={dur - FADE:.2f}:d={FADE}[v];"
                         f"[1:a]aresample=44100,apad=whole_dur={dur:.2f}[a]")
                run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i",
                     os.path.join(folder, "f%05d.jpg"), "-i", x["audio"], "-filter_complex", graph,
                     "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}",
                     "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
                     "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", seg])
                shutil.rmtree(folder, ignore_errors=True)
                seg_paths.append(seg)
                offset += dur
                print(f"[REEL] scene {i + 1}/{len(scenes)} {sc['kind']}: {n} frames, {dur:.1f}s")
            browser.close()

        # 3) join the scenes
        listing = os.path.join(work, "list.txt")
        with open(listing, "w", encoding="utf-8") as f:
            for sp in seg_paths:
                f.write(f"file '{sp}'\n")
        joined = os.path.join(work, "joined.mp4")
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", joined])
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", joined, "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
             "-ar", "44100", "-af", "aresample=async=1", "-movflags", "+faststart", out_path])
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
