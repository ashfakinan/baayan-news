"""Bangla text-to-speech for the book Reels. Free engines only.

synth(text, out_path) -> seconds. Tries edge-tts (Microsoft neural voices) 3 times, then gTTS (Google).
CLI: python voice.py samples <folder>   writes one sample per voice so you can listen and choose.
Testing without internet: BOOK_FAKE_VOICE=1 writes a quiet tone of a realistic length instead.
"""
import asyncio
import os
import subprocess
import sys
import time

SAMPLE_TEXT = "ছোট একটা অভ্যাস কি সত্যিই জীবন বদলাতে পারে? বড় পরিবর্তন একদিনে আসে না। প্রতিদিনের ছোট ছোট কাজ জমে জমেই বড় ফল দেয়।"
SAMPLE_VOICES = ["bn-BD-NabanitaNeural", "bn-BD-PradeepNeural", "bn-IN-TanishaaNeural", "bn-IN-BashkarNeural"]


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


def _edge(text: str, out: str, voice: str, rate: str) -> None:
    import edge_tts

    async def run():
        await edge_tts.Communicate(text, voice, rate=rate).save(out)

    asyncio.run(run())


def _gtts(text: str, out: str) -> None:
    from gtts import gTTS
    gTTS(text=text, lang="bn").save(out)


def _ok(path: str) -> bool:
    return os.path.exists(path) and os.path.getsize(path) > 1500 and duration(path) > 0.4


def synth(text: str, out: str, voice: str = "bn-BD-NabanitaNeural", rate: str = "+0%") -> float:
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    text = " ".join(text.split())
    if os.environ.get("BOOK_FAKE_VOICE") == "1":
        _fake(text, out)
        return duration(out)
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


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "samples":
        samples(sys.argv[2])
    else:
        print("Usage: python voice.py samples <folder>")
