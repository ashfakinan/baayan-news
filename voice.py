"""Bangla text-to-speech for the book Reels.

synth(text, out_path, voice, rate) -> seconds of audio written to out_path (mp3).

Engine order:
  1. Gemini TTS (gemini-3.8-flash-tts) with your Gemini API keys. Voice and style come from data/book/config.json.
  2. edge-tts (Microsoft neural voices), 3 tries.
  3. gTTS (Google Translate voice).

One video never mixes voices: if Gemini fails on the first scene, the whole video uses edge-tts.
If Gemini works on the first scene but fails later, the build stops with an error instead of mixing two voices.

CLI:
  python voice.py samples <folder>   edge-tts and gTTS samples
  python voice.py gemini <folder>    Gemini diagnosis: lists voices, tries each request shape, saves samples
Testing without internet: BOOK_FAKE_VOICE=1 writes a quiet tone of a realistic length instead.
"""
import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import time

import requests

CONFIG_PATH = "data/book/config.json"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
SAMPLE_TEXT = "ছোট একটা অভ্যাস কি সত্যিই জীবন বদলাতে পারে? বড় পরিবর্তন একদিনে আসে না। প্রতিদিনের ছোট ছোট কাজ জমে জমেই বড় ফল দেয়।"
SAMPLE_VOICES = ["bn-BD-NabanitaNeural", "bn-BD-PradeepNeural", "bn-IN-TanishaaNeural", "bn-IN-BashkarNeural"]
DEFAULT_STYLE = ("Friendly, warm and calm storyteller. Speak natural Bangla with a Bangladeshi accent, "
                 "at a slightly slow, clear pace, with short natural pauses.")
SHAPES = ("generate", "interactions")

_STATE = {"dead": False, "used": False, "voice": None, "shape": None, "last_call": 0.0, "key_i": 0}


# ---------------------------------------------------------------- helpers
def duration(path: str) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                        "default=nw=1:nk=1", path], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def _fake(text: str, out: str) -> None:
    secs = max(1.5, len(text.split()) * 0.36)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=180:sample_rate=44100:duration={secs:.2f}", "-af", "volume=0.05",
                    "-c:a", "libmp3lame", out], check=True)


def _ok(path: str) -> bool:
    return os.path.exists(path) and os.path.getsize(path) > 1500 and duration(path) > 0.4


def _cfg() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _keys() -> list:
    return [k for k in (os.environ.get("GEMINI_API_KEY", "").strip(),
                        os.environ.get("GEMINI_API_KEY_2", "").strip()) if k]


# ---------------------------------------------------------------- Gemini TTS
def _find_audio_b64(obj):
    """Longest base64 string stored under a 'data' key anywhere in the JSON reply."""
    best = ""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k == "data" and isinstance(v, str) and len(v) > len(best):
                    best = v
                elif isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return best


def _request(shape: str, text: str, style: str, voice: str, model: str, key: str):
    """One HTTP call. Returns (status_code, parsed_json_or_text)."""
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    if shape == "generate":
        url = f"{GEMINI_BASE}/models/{model}:generateContent"
        body = {
            "contents": [{"role": "user", "parts": [{"text": text, "speech_metadata": {"style": style}}]}],
            "generation_config": {"response_modalities": ["AUDIO"],
                                  "speech_config": {"voice_config": {"voice": voice}}},
        }
    else:
        url = f"{GEMINI_BASE}/interactions"
        body = {
            "model": model,
            "input": [{"type": "user_input", "content": [{
                "type": "text", "text": text,
                "annotations": [{"type": "speech_metadata", "style": style}]}]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": voice}]},
        }
    r = requests.post(url, headers=headers, json=body, timeout=120)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, r.text


def _to_mp3(raw: bytes, out: str, tempo: float) -> None:
    fd, tmp = tempfile.mkstemp(suffix=".audio")
    os.close(fd)
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
        cmd = ["ffmpeg", "-y", "-loglevel", "error"]
        if not raw[:4] == b"RIFF":          # headerless 16-bit PCM, Gemini default sample rate 24000
            cmd += ["-f", "s16le", "-ar", "24000", "-ac", "1"]
        cmd += ["-i", tmp, "-ar", "44100", "-ac", "1"]
        if abs(tempo - 1.0) > 0.01:
            cmd += ["-af", f"atempo={tempo:.3f}"]
        cmd += ["-c:a", "libmp3lame", "-q:a", "3", out]
        subprocess.run(cmd, check=True)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _short(err) -> str:
    s = err if isinstance(err, str) else json.dumps(err, ensure_ascii=False)
    return s[:350].replace("\n", " ")


def _gemini_once(text: str, out: str, cfg: dict, shape: str, voice: str) -> None:
    """Make one clip with the given shape and voice. Retries rate limits. Raises on failure."""
    keys = _keys()
    model = cfg.get("gemini_model") or "gemini-3.8-flash-tts"
    style = cfg.get("gemini_style") or DEFAULT_STYLE
    tempo = float(cfg.get("gemini_tempo") or 1.0)
    gap = float(cfg.get("gemini_min_gap_sec") or 6)
    waits = [15, 30, 60, 90]
    last = "no attempt"
    for attempt in range(len(waits) + 1):
        wait_gap = gap - (time.time() - _STATE["last_call"])
        if wait_gap > 0:
            time.sleep(wait_gap)
        key = keys[_STATE["key_i"] % len(keys)]
        status, data = _request(shape, text, style, voice, model, key)
        _STATE["last_call"] = time.time()
        if status == 200:
            b64 = _find_audio_b64(data)
            if len(b64) > 1000:
                _to_mp3(base64.b64decode(b64), out, tempo)
                if _ok(out):
                    return
                last = "audio decoded but file was empty or too short"
            else:
                last = f"200 but no audio in reply: {_short(data)}"
        else:
            last = f"HTTP {status}: {_short(data)}"
            if status in (400, 401, 403, 404):
                raise RuntimeError(last)          # not a temporary problem
        print(f"[VOICE] Gemini ({shape}, {voice}) attempt {attempt + 1}: {last}")
        _STATE["key_i"] += 1                      # try the other key next
        if attempt < len(waits):
            time.sleep(waits[attempt])
    raise RuntimeError(last)


def _gemini(text: str, out: str, cfg: dict) -> None:
    voice = cfg.get("gemini_voice") or "Finn"
    if _STATE["voice"]:                           # already proven in this run
        _gemini_once(text, out, cfg, _STATE["shape"], _STATE["voice"])
        return
    voices = [voice]
    fb = cfg.get("gemini_fallback_voice")
    if fb and fb != voice:
        voices.append(fb)
    err = "not tried"
    for v in voices:
        for shape in SHAPES:
            try:
                _gemini_once(text, out, cfg, shape, v)
                _STATE["voice"], _STATE["shape"] = v, shape
                print(f"[VOICE] Gemini works: voice={v} shape={shape}")
                return
            except Exception as exc:
                err = str(exc)
                print(f"[VOICE] Gemini ({shape}, {v}) failed: {err[:250]}")
    raise RuntimeError(err)


# ---------------------------------------------------------------- edge-tts and gTTS
def _edge(text: str, out: str, voice: str, rate: str) -> None:
    import edge_tts

    async def run():
        await edge_tts.Communicate(text, voice, rate=rate).save(out)

    asyncio.run(run())


def _gtts(text: str, out: str) -> None:
    from gtts import gTTS
    gTTS(text=text, lang="bn").save(out)


# ---------------------------------------------------------------- public API
def synth(text: str, out: str, voice: str = "bn-IN-BashkarNeural", rate: str = "+0%") -> float:
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    text = " ".join(text.split())
    if os.environ.get("BOOK_FAKE_VOICE") == "1":
        _fake(text, out)
        return duration(out)

    cfg = _cfg()
    if cfg.get("use_gemini", True) and _keys() and not _STATE["dead"]:
        try:
            _gemini(text, out, cfg)
            if _ok(out):
                _STATE["used"] = True
                return duration(out)
            raise RuntimeError("Gemini clip was empty")
        except Exception as exc:
            print(f"[VOICE] Gemini failed: {str(exc)[:250]}")
            if _STATE["used"]:
                raise RuntimeError("Gemini voice failed in the middle of a video. "
                                   "Stopping so two voices are never mixed. Run again later.")
            _STATE["dead"] = True
            print("[VOICE] Using edge-tts for this whole video.")

    for attempt in range(3):
        try:
            _edge(text, out, voice, rate)
            if _ok(out):
                return duration(out)
        except Exception as exc:
            print(f"[VOICE] edge-tts attempt {attempt + 1} failed: {type(exc).__name__}: {str(exc)[:150]}")
        time.sleep(3 * (attempt + 1))
    print("[VOICE] edge-tts failed, trying gTTS")
    try:
        _gtts(text, out)
        if _ok(out):
            return duration(out)
    except Exception as exc:
        print(f"[VOICE] gTTS failed: {type(exc).__name__}: {str(exc)[:150]}")
    raise RuntimeError("No voice engine worked. The video is not built without a voice.")


# ---------------------------------------------------------------- CLI
def samples(folder: str) -> None:
    os.makedirs(folder, exist_ok=True)
    for v in SAMPLE_VOICES:
        path = os.path.join(folder, f"sample_{v}.mp3")
        try:
            _edge(SAMPLE_TEXT, path, v, "+0%")
            print(f"[OK] {v}: {duration(path):.1f}s")
        except Exception as exc:
            print(f"[FAIL] {v}: {type(exc).__name__}: {str(exc)[:150]}")
    path = os.path.join(folder, "sample_gtts.mp3")
    try:
        _gtts(SAMPLE_TEXT, path)
        print(f"[OK] gTTS: {duration(path):.1f}s")
    except Exception as exc:
        print(f"[FAIL] gTTS: {type(exc).__name__}: {str(exc)[:150]}")


def gemini_diagnosis(folder: str) -> None:
    os.makedirs(folder, exist_ok=True)
    cfg = _cfg()
    keys = _keys()
    if not keys:
        print("[FAIL] No GEMINI_API_KEY in this run. Check the repo secret name.")
        return
    key = keys[0]
    model = cfg.get("gemini_model") or "gemini-3.8-flash-tts"
    style = cfg.get("gemini_style") or DEFAULT_STYLE
    print(f"[INFO] model={model} style={style}")
    try:
        r = requests.get(f"{GEMINI_BASE}/voices", headers={"x-goog-api-key": key}, timeout=60)
        print(f"[INFO] voices list: HTTP {r.status_code} {r.text[:1500].replace(chr(10), ' ')}")
    except Exception as exc:
        print(f"[INFO] voices list failed: {type(exc).__name__}: {str(exc)[:150]}")
    voices = []
    for v in (cfg.get("gemini_voice") or "Finn", "Kore"):
        if v not in voices:
            voices.append(v)
    ok_count = 0
    for v in voices:
        for shape in SHAPES:
            time.sleep(6)
            try:
                status, data = _request(shape, SAMPLE_TEXT, style, v, model, key)
                b64 = _find_audio_b64(data) if status == 200 else ""
                if status == 200 and len(b64) > 1000:
                    path = os.path.join(folder, f"gemini_{v}_{shape}.mp3")
                    _to_mp3(base64.b64decode(b64), path, 1.0)
                    print(f"[OK] voice={v} shape={shape}: {duration(path):.1f}s")
                    ok_count += 1
                else:
                    print(f"[FAIL] voice={v} shape={shape}: HTTP {status} {_short(data)}")
            except Exception as exc:
                print(f"[FAIL] voice={v} shape={shape}: {type(exc).__name__}: {str(exc)[:200]}")
    print(f"[DONE] {ok_count} sample(s) made. If 0, copy the [FAIL] lines to Claude.")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "samples":
        samples(sys.argv[2])
    elif len(sys.argv) >= 3 and sys.argv[1] == "gemini":
        gemini_diagnosis(sys.argv[2])
    else:
        print("Usage: python voice.py samples <folder>  |  python voice.py gemini <folder>")
