"""Writes the Bangla Reel script for the next unposted episode of the book (Gemini, same keys and
fallback logic as writer.py).

Usage: python book_writer.py [ep_id]
- First run: reads data/book/as_a_man_thinketh.txt and cuts it into episodes (data/book_episodes.json).
- Then picks the next episode without a script, asks Gemini, validates the result, saves it.
- Exit code 1 when no script could be written (the workflow then stops and GitHub emails you).
"""
import json
import re
import sys

from book_common import (BOOK, EPISODES_PATH, find_episode, load_episodes, next_episode, now_iso,
                         plan_episodes, save_episodes, text_sha)
import writer  # only its Gemini helper is reused; the news writer itself is untouched

MAX_ATTEMPTS_PER_EPISODE = 3   # after this many failed runs the episode is skipped so the book never stalls

SYSTEM_PROMPT = """You write short Bangla voiceover scripts for BAAYAN (বয়ান), a Bangla learning page for young Bangladeshis (16-30).
Each video teaches ONE idea from a public-domain book in about 40 seconds. A Bangla text-to-speech voice reads it aloud while big text shows on screen.

INPUT: one passage of the book "As a Man Thinketh" by James Allen.

IDEAS
- Use ONLY ideas that are in the passage. Never add facts, statistics, studies, names, or claims about real people or events.
- Pick the single most useful idea in the passage and teach just that idea, plainly.
- The "example" scene is a small made-up everyday situation (for example a student or a job seeker) and must start with "ধরুন". Never present it as a real event.
- Neutral and respectful. No religion, no politics, no promises about money, health or success. No hype, no clickbait.

SCENES: exactly 5 scenes, in this order, with these kinds:
1 hook: a question or a surprising plain statement that makes the viewer stay. Max 14 words.
2 idea: the core idea.
3 idea: the reason or the deeper point.
4 example: the made-up everyday situation.
5 takeaway: one small thing the viewer can try. No promise of results.

"voice" (read aloud by the TTS engine)
- Pure Bangla letters only. NO English letters, NO digits of any kind (write numbers as Bangla words), NO emoji, NO quotation marks, NO brackets, NO symbols such as % or &.
- Short sentences, max 14 words each, each ending with "।" or "?".
- Everyday spoken Bangla, like a smart friend explaining. Not a stiff word-for-word translation.
- 10 to 24 words per scene, 65 to 115 words in total.

"screen" (the big text on the video)
- Max 55 characters. The key phrase of that scene only, not the sentence that is read aloud. Bangla. English names are allowed here.

"quote_en": one short line (max 22 words) copied EXACTLY, word for word, from the passage. Use "" if no line is good.
"quote_bn": that line's meaning in simple spoken Bangla (pure Bangla letters, no digits, max 25 words). "" if quote_en is "".
"title": Bangla title of the idea, max 45 characters.
"caption": 2 or 3 short Bangla sentences for the post (what the idea is and why it helps), ending with one simple question to the viewer. Max 350 characters.

Return ONLY valid JSON:
{"title": "...", "scenes": [{"kind": "hook", "voice": "...", "screen": "..."}, {"kind": "idea", ...}, {"kind": "idea", ...}, {"kind": "example", ...}, {"kind": "takeaway", ...}], "quote_en": "...", "quote_bn": "...", "caption": "..."}

STYLE EXAMPLE (style only, never reuse its content), for a passage about small habits:
{"title": "ছোট অভ্যাসের শক্তি", "scenes": [
{"kind": "hook", "voice": "ছোট একটা অভ্যাস কি সত্যিই জীবন বদলাতে পারে?", "screen": "ছোট অভ্যাস, বড় বদল"},
{"kind": "idea", "voice": "বড় পরিবর্তন একদিনে আসে না। প্রতিদিনের ছোট ছোট কাজ জমে জমেই বড় ফল দেয়।", "screen": "প্রতিদিনের ছোট কাজ"},
{"kind": "idea", "voice": "কারণ আমরা যা বারবার করি, আমাদের চরিত্র আসলে তা-ই হয়ে যায়।", "screen": "বারবার করাই চরিত্র"},
{"kind": "example", "voice": "ধরুন একজন শিক্ষার্থী রোজ শুধু দশ মিনিট পড়ে। এক বছর পর সে অনেক এগিয়ে থাকে।", "screen": "রোজ দশ মিনিট"},
{"kind": "takeaway", "voice": "আজ একটা ছোট কাজ বেছে নিন। সেটা কাল আবার করুন।", "screen": "একটা ছোট কাজ বেছে নিন"}],
"quote_en": "", "quote_bn": "", "caption": "বড় বদলের শুরু ছোট একটা অভ্যাস থেকে। আপনি কোন ছোট কাজটা রোজ করতে চান?"}"""

RETRY_NOTE = ("\n\nYour previous answer was rejected: {why}\nFix exactly that and return the full JSON again. "
              "Remember: voice = pure Bangla letters only, no English letters, no digits.")

_LATIN = re.compile(r"[A-Za-z]")
_DIGIT = re.compile(r"[0-9\u09E6-\u09EF]")
_BANGLA = re.compile(r"[\u0980-\u09FF]")
_JUNK = re.compile(r"[\"“”‘’'*_#`<>\[\]{}()%&@^~|\\]")
KINDS = ("hook", "idea", "idea", "example", "takeaway")


def parse_json(text: str | None) -> dict | None:
    if not text:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.M).strip()
    cands = [t]
    m = re.search(r"\{.*\}", t, re.S)
    if m:
        cands.append(m.group(0))
    for cand in cands:
        try:
            d = json.loads(cand)
            return d if isinstance(d, dict) else None
        except Exception:
            continue
    return None


def _norm(s: str) -> str:
    s = s.lower()
    s = s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'").replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", s).strip()


def _clean_voice(s: str) -> str:
    s = _JUNK.sub("", str(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def validate(d: dict | None, source: str) -> tuple[dict | None, str]:
    """Returns (clean script, "") or (None, why it was rejected)."""
    if not d:
        return None, "not valid JSON"
    scenes_in = d.get("scenes")
    if not isinstance(scenes_in, list) or len(scenes_in) != 5:
        return None, "scenes must be a list of exactly 5"
    scenes, total = [], 0
    for i, sc in enumerate(scenes_in):
        if not isinstance(sc, dict):
            return None, f"scene {i + 1} is not an object"
        voice = _clean_voice(sc.get("voice"))
        screen = re.sub(r"[ \t]+", " ", str(sc.get("screen") or "")).strip()
        if _LATIN.search(voice):
            return None, f"scene {i + 1} voice contains English letters"
        if _DIGIT.search(voice):
            return None, f"scene {i + 1} voice contains digits"
        if not _BANGLA.search(voice):
            return None, f"scene {i + 1} voice is not Bangla"
        words = len(voice.split())
        if words < 5 or words > 30:
            return None, f"scene {i + 1} voice has {words} words (need 10 to 24)"
        if not screen or len(screen) > 60:
            return None, f"scene {i + 1} screen text is empty or longer than 55 characters"
        total += words
        kind = sc.get("kind") if sc.get("kind") in ("hook", "idea", "example", "takeaway") else KINDS[i]
        scenes.append({"kind": kind, "voice": voice, "screen": screen})
    if total < 55 or total > 140:
        return None, f"total voice is {total} words (need 65 to 115)"
    if not scenes[3]["voice"].startswith("ধরুন"):
        return None, 'scene 4 (example) must start with "ধরুন"'
    title = re.sub(r"\s+", " ", str(d.get("title") or "")).strip()
    caption = re.sub(r"[ \t]+", " ", str(d.get("caption") or "")).strip()
    if not title or len(title) > 60 or not _BANGLA.search(title):
        return None, "title missing, too long, or not Bangla"
    if len(caption) < 40 or len(caption) > 450 or not _BANGLA.search(caption):
        return None, "caption missing, too short/long, or not Bangla"
    quote_en = re.sub(r"\s+", " ", str(d.get("quote_en") or "")).strip()
    quote_bn = _clean_voice(d.get("quote_bn"))
    if quote_en:
        ok = (len(quote_en.split()) <= 26 and _norm(quote_en) in _norm(source)
              and _BANGLA.search(quote_bn) and not _LATIN.search(quote_bn) and not _DIGIT.search(quote_bn))
        if not ok:           # a quote that is not word-for-word in the book is dropped, never shown
            quote_en, quote_bn = "", ""
    return {"title": title, "scenes": scenes, "quote_en": quote_en, "quote_bn": quote_bn, "caption": caption}, ""


def write_script(source: str) -> tuple[dict | None, str]:
    prompt = f"BOOK PASSAGE:\n\n{source}"
    why = ""
    for attempt in range(2):
        out = writer.call_gemini(SYSTEM_PROMPT, prompt + (RETRY_NOTE.format(why=why) if why else ""))
        if out is None:
            return None, "Gemini returned nothing (quota, outage or missing key)"
        script, why = validate(parse_json(out), source)
        if script:
            return script, ""
        print(f"[WRITER] attempt {attempt + 1} rejected: {why}")
    return None, why


def ensure_plan() -> dict:
    data = load_episodes()
    try:
        with open(BOOK["text_path"], "r", encoding="utf-8") as f:
            raw = f.read()
    except FileNotFoundError:
        print(f"[ERROR] {BOOK['text_path']} not found. Upload the book text there (see the guide).")
        sys.exit(1)
    sha = text_sha(raw)
    if data.get("episodes"):
        if data.get("text_sha") != sha:
            print("[WARN] The book text file changed after the plan was made. Keeping the existing plan.")
        return data
    eps = plan_episodes(raw)
    if not eps:
        print("[ERROR] Could not find any text to cut into episodes. Is the file empty?")
        sys.exit(1)
    data = {"book": BOOK, "text_sha": sha, "created_at": now_iso(), "episodes": eps}
    save_episodes(data)
    print(f"[PLAN] {len(eps)} episodes planned, about {eps[0]['words']} words each.")
    return data


def main() -> None:
    forced = sys.argv[1] if len(sys.argv) > 1 else ""
    data = ensure_plan()
    ep = next_episode(data, forced)
    if not ep:
        print("[DONE] Every episode is posted or skipped. Add the next book.")
        sys.exit(0)
    if ep.get("script") and ep.get("status") in ("scripted", "rendered"):
        print(f"[WRITER] {ep['id']} already has a script. Nothing to write.")
        return
    print(f"[WRITER] Writing {ep['id']} ({ep['words']} words of book text)")
    script, why = write_script(ep["source"])
    if not script:
        ep["attempts"] = ep.get("attempts", 0) + 1
        ep["last_error"] = why
        if ep["attempts"] >= MAX_ATTEMPTS_PER_EPISODE:
            ep["status"] = "skipped"
            print(f"[WRITER] {ep['id']} failed {ep['attempts']} runs, skipping it. Reason: {why}")
        save_episodes(data)
        print(f"[ERROR] No script for {ep['id']}: {why}")
        sys.exit(1)
    ep["script"], ep["status"], ep["scripted_at"] = script, "scripted", now_iso()
    ep.pop("last_error", None)
    save_episodes(data)
    print(f"[WRITER] {ep['id']} ready: {script['title']}")


if __name__ == "__main__":
    main()
