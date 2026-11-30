"""Writes neutral Bangla drafts. Fallback order: Groq -> OpenRouter -> Gemini."""
import json
import os
import re

import requests

from common import DRAFTS_PATH, LATEST_PATH, QUESTIONS, SEEN_PATH, load_json, now_iso, save_json

GEMINI_TIMEOUT = 40
OTHER_TIMEOUT = 60

# Hard limits (characters). Small slack over the prompt limits; over this = rejected, next provider tries.
LIMITS = {"headline": 80, "bullet": 68, "hook": 70, "answer": 115}

FOCUS = {
    "AI": "what it means for a normal person (price, job, phone, money, safe use). Explain jargon.",
    "Tech": "what it means for a normal person (price, job, phone, money). Explain jargon.",
    "Business": "what it means for a normal person (price, job, money). Explain jargon.",
    "Sports": "the stakes: table position, what the result changes, or who the player/club is.",
    "Jobs": "which roles or skills are affected and what it means for Bangladeshis. Do not invent a Bangladesh link; if none is in the input, describe the roles only.",
}

SYSTEM_PROMPT = """You are the writer for BAAYAN (বয়ান), a neutral news page for young Bangladeshis who care about tech, AI, business and sports. Write in simple, natural Bangla.

RULES
- Use ONLY facts in the input (title, summary, source). Never invent facts, numbers, dates, names or quotes. If background is not in the input, do not add it.
- Never guess effects. Do not write what "may" or "could" happen unless the input says so. Say only what the input supports.
- Neutral and fact-first. No hype, no opinion, no clickbait, no emotional words, no framing by nationality or religion.
- NAMES STAY IN ENGLISH. Write names of companies, products, brands, apps, people, clubs, teams, leagues and tournaments in English letters exactly as in the input (Nvidia, Jensen Huang, OpenAI, iPhone, Manchester City, Premier League). Never spell them in Bangla letters, because readers will not recognize them. Job titles like CEO also stay in English.
- Attach Bangla endings to English names with a hyphen: Nvidia-র, Jensen Huang-কে, Arsenal-কে.
- Only Bangladesh-related names stay in Bangla: বাংলাদেশ, ঢাকা, বাংলাদেশ ক্রিকেট দল, etc.
- Keep popular English words as spoken (AI, chip, startup, app). If another technical term is unavoidable, explain it in a few words.
- EXPLAIN THE KEY TERM. If the story uses a term a 16-year-old may not know (emerging market, inflation, IPO, valuation, tariff, chip, etc.), explain it in one short plain sentence. This is a general definition only: never add story facts, examples or numbers that are not in the input. Keep the term in English, then explain: "Emerging market মানে ...".
- Headline numbers must say what they are a number of (for example "বিশ্ব অর্থনীতির ৫৩%", not just "৫৩%").
- If the input mentions Bangladesh (price, service, company, players), say so clearly. Never invent a Bangladesh link.
- If the input is a rumor, plan, report or prediction, say so plainly (e.g. "এখনো নিশ্চিত নয়", "প্রতিবেদন অনুযায়ী").
- No question marks and no emojis in headline or bullets.

FIELDS AND HARD LIMITS (count characters; shorter is better)
- headline: max 70. Full story in plain words: [who] + [did what] + [number/effect that matters].
- bullets: exactly 3 strings, max 60 each. Every bullet must add NEW information. Never say the same thing twice.
  Bullet 1: if the story has a hard term, explain it in plain words (see EXPLAIN THE KEY TERM); otherwise say what happened.
  Bullet 2: the key number or fact, and what it is a number of or what it means.
  Bullet 3: why it matters to a normal reader, but only as far as the input supports it. If the input gives no effect, state the next plain fact from the input (who, when, what is still unknown). No filler like "এটি পরিবর্তন নির্দেশ করে".
  Follow the bullets focus in the input. Do not repeat the headline.
- hook: max 60. One curiosity question. Not clickbait; the story must answer it.
- answers: exactly 3 strings, max 100 each, plain Bangla, answering the 3 questions given in the input, in order.
  If the input does not say what happens next, write "এ বিষয়ে এখনো কিছু জানানো হয়নি।"

Return ONLY valid JSON:
{"headline": "...", "bullets": ["...", "...", "..."], "hook": "...", "answers": ["...", "...", "..."]}

GOOD EXAMPLES (style only; never reuse their facts)

Tech input: "Samsung says new phone gets 7 years of software updates"
{"headline": "Samsung নতুন ফোনে ৭ বছর সফটওয়্যার আপডেট দেবে",
 "bullets": ["নতুন ফোনে ৭ বছর আপডেট মিলবে।", "আপডেটে নিরাপত্তা ও নতুন ফিচার আসে।", "ঘন ঘন ফোন বদলাতে হবে না।"],
 "hook": "একটা ফোন কত বছর চালানো যায়?",
 "answers": ["সফটওয়্যার আপডেট মানে কোম্পানির পাঠানো নিরাপত্তা ও নতুন ফিচার।", "বেশি বছর আপডেট পেলে একই ফোন বেশি দিন চালানো যায়, খরচ কমে।", "বাংলাদেশে দাম ও বাজারে আসার সময় এখনো জানানো হয়নি।"]}

Sports (match) input: "Manchester City beat Arsenal 2-1, go top of table"
{"headline": "Manchester City ২-১ গোলে Arsenal-কে হারিয়ে লিগের শীর্ষে",
 "bullets": ["Manchester City জিতেছে ২-১ গোলে।", "জয়ে ৬৮ পয়েন্ট নিয়ে এক নম্বরে।", "Arsenal নেমে গেছে দুইয়ে।"],
 "hook": "লিগের শীর্ষে কে বসল?",
 "answers": ["Manchester City ২-১ গোলে Arsenal-কে হারিয়েছে।", "এই ম্যাচের পর পয়েন্ট টেবিলের শীর্ষ দল বদলে গেছে।", "পরের ম্যাচের তারিখ খবরে উল্লেখ নেই।"]}

Sports (transfer) input: "Liverpool in talks to sign midfielder Jones"
{"headline": "Liverpool মিডফিল্ডার Jones-কে কিনতে আলোচনায়",
 "bullets": ["Liverpool মিডফিল্ডার Jones-কে চায়।", "আলোচনা চলছে, চুক্তি হয়নি।", "ক্লাব এখনো কিছু ঘোষণা করেনি।"],
 "hook": "Jones কি সত্যিই Liverpool-এ যাচ্ছেন?",
 "answers": ["Liverpool Jones-কে কেনার জন্য কথা বলছে বলে খবরে এসেছে।", "চুক্তি হলে ক্লাবের মাঝমাঠে নতুন খেলোয়াড় যোগ হবে।", "ক্লাবের ঘোষণা না আসা পর্যন্ত খবরটি নিশ্চিত নয়।"]}

Business input: "Emerging markets to overtake developed economies by 2034, report says"
{"headline": "২০৩৪ সালে Emerging market হবে বিশ্ব অর্থনীতির ৫৩%",
 "bullets": ["Emerging market মানে দ্রুত বাড়তে থাকা অর্থনীতি।", "বিশ্ব অর্থনীতিতে এদের অংশ ৩৯% থেকে ৫৩% হবে।", "প্রতিবেদন অনুযায়ী উন্নত দেশগুলোকে ছাড়িয়ে যাবে।"],
 "hook": "কোন দেশগুলো অর্থনীতিতে এগিয়ে যাচ্ছে?",
 "answers": ["একটি প্রতিবেদন বলছে দ্রুত বাড়তে থাকা অর্থনীতিগুলো ২০৩৪ সালে এগিয়ে যাবে।", "প্রতিবেদনে বিশ্ব অর্থনীতিতে এদের অংশ বাড়ার কথা বলা হয়েছে।", "এরপর কী হবে, তা নিয়ে প্রতিবেদনে কিছু জানানো হয়নি।"]}

BAD EXAMPLES (never write like this)
- Business: headline "বিশাল ধাক্কা! শেয়ারবাজারে ধস", bullets ["শেয়ারবাজারে ধস নেমেছে।", ...]
  Wrong: hype word, headline has no number or cause, bullet repeats the headline.
- Tech: bullet "নতুন LLM-এ MoE আর্কিটেকচার ব্যবহার হয়েছে।"
  Wrong: jargon unexplained, says nothing about what it means for a normal person.
- Sports transfer: headline "রোনালদোকে নিয়ে বড় খবর! ক্লাব বদল নিশ্চিত"
  Wrong: clickbait, calls a rumor confirmed, no official announcement in the input.
- Business: headline "নভিডিয়া সিইও জেনসেন হুয়াং কংগ্রেসে প্রশ্নের মুখে"
  Wrong: names spelled in Bangla letters nobody recognizes. Correct: "Nvidia CEO Jensen Huang কংগ্রেসে প্রশ্নের মুখে".
- Business: bullets ["অর্থনীতির অংশ ৩৯% থেকে ৫৩% বাড়বে।", "শেয়ার বাড়লে উন্নত অর্থনীতিকে ছাড়িয়ে যাবে।", "এটি বিশ্ব অর্থনীতির গঠন পরিবর্তন নির্দেশ করে।"]
  Wrong: hard term never explained, bullets 1 and 2 say the same thing, bullet 3 is empty filler.
- Business: bullet "এতে দাম ও চাকরিতে প্রভাব পড়তে পারে।"
  Wrong: guesses effects that the input does not state."""

# ---------- status (decided by code, not AI) ----------
RUMOR_RE = re.compile(
    r"\b(rumou?rs?|reportedly|leaks?|leaked|in talks|close to|set to|expected to|sources say|"
    r"tipped|linked with|plans to|could|might)\b", re.I)
MAY_RE = re.compile(r"\bmay\b")  # lowercase only, so the month "May" is not a rumor word
OFFICIAL_WORDS = ["official", "officially", "announce", "announces", "announced", "completes",
                  "completed", "confirm", "confirms", "confirmed", "unveil", "unveils"]
TRANSFER_RE = re.compile(r"\b(transfer|signing|signed|loan|joins?)\b|\bsigns?\b(?!\s+of\b)")
LIVE_RE = re.compile(r"\b(live|injury|injured|ruled out|doubt|breaking)\b")
RESULT_RE = re.compile(r"\d+\s*[-–]\s*\d+|\b(beat|beats|wins|defeat|defeats|draw|draws)\b")
FIRST_PARTY = {"OpenAI", "Google AI", "Anthropic"}  # company's own announcement
TRUSTED_RESULTS = {"BBC Sport", "BBC Cricket", "BBC Football", "ESPN"}


def status_for(item: dict) -> str:
    title = f" {item['title'].lower()} "
    blob = f"{title} {item.get('summary', '')[:300].lower()} "
    cat = item["category"]

    if RUMOR_RE.search(item["title"]) or MAY_RE.search(item["title"]):
        return "অনিশ্চিত"
    if cat == "Sports" and TRANSFER_RE.search(title):
        official = any(w in blob for w in OFFICIAL_WORDS)
        return "নিশ্চিত" if official else "অনিশ্চিত"
    if cat == "Sports" and LIVE_RE.search(title):
        return "আপডেট চলছে"
    if item.get("sources_count", 1) >= 2:
        return "নিশ্চিত"
    if cat == "Sports" and RESULT_RE.search(title) and item["source"] in TRUSTED_RESULTS:
        return "নিশ্চিত"
    if item["source"] in FIRST_PARTY:
        return "নিশ্চিত"
    return "আপডেট চলছে"


# ---------- prompt / parsing ----------
def build_prompt(item: dict) -> str:
    qs = QUESTIONS.get(item["category"], QUESTIONS["Tech"])
    return (
        f"Category: {item['category']}\nSource: {item['source']}\nTitle: {item['title']}\n"
        f"Published: {item.get('published', '')}\nSummary: {item.get('summary', '')}\n\n"
        f"bullets focus: {FOCUS.get(item['category'], FOCUS['Tech'])}\n"
        f"answers must answer these 3 questions in order: {' / '.join(qs)}"
    )


def parse_json(text: str) -> dict | None:
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except Exception:
        return None
    headline = str(d.get("headline", "")).strip()
    hook = str(d.get("hook", "")).strip()
    rb = d.get("bullets", [])
    bullets = [str(x).strip() for x in rb if str(x).strip()] if isinstance(rb, list) else []
    raw = d.get("answers", [])
    answers = [str(a).strip() for a in raw if str(a).strip()] if isinstance(raw, list) else []
    if not headline or not hook or len(bullets) < 3 or len(answers) < 3:
        print("[WARN] Draft rejected: missing field")
        return None
    bullets = bullets[:3]
    answers = answers[:3]
    if (len(headline) > LIMITS["headline"] or len(hook) > LIMITS["hook"]
            or any(len(x) > LIMITS["bullet"] for x in bullets)
            or any(len(a) > LIMITS["answer"] for a in answers)):
        print(f"[WARN] Draft rejected: too long (h={len(headline)} b={[len(x) for x in bullets]} k={len(hook)})")
        return None
    if any(x in headline or headline in x for x in bullets):
        print("[WARN] Draft rejected: bullet repeats headline")
        return None
    return {"headline": headline, "bullets": bullets, "hook": hook, "answers": answers}


def _err(provider: str, model: str, r) -> None:
    print(f"[WARN] {provider} {model} -> {r.status_code}: {r.text[:160].replace(chr(10), ' ')}")


def gemini_models(key: str) -> list[str]:
    """Ask Google which flash models exist right now (newest stable first)."""
    found = []
    try:
        r = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={key}&pageSize=200", timeout=30)
        r.raise_for_status()
        for m in r.json().get("models", []):
            name = m.get("name", "").replace("models/", "")
            if "generateContent" not in m.get("supportedGenerationMethods", []):
                continue
            mt = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-(?:flash|hydrogen)(-lite)?", name)
            if mt:
                found.append((-float(mt.group(1)), bool(mt.group(2)), name))
    except Exception as exc:
        print(f"[WARN] Gemini model list failed: {exc}")
    names = [n for _, _, n in sorted(found)]
    out = []
    for n in ["gemini-4-hydrogen"] + names[:3] + ["gemini-flash-latest"]:
        if n not in out:
            out.append(n)
    return out


def call_gemini(prompt: str, key: str) -> str | None:
    if not key:
        return None
    for model in gemini_models(key)[:2]:  # only 2 tries so runs stay fast
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        }
        try:
            r = requests.post(url, json=payload, timeout=GEMINI_TIMEOUT)
        except Exception as exc:
            print(f"[WARN] Gemini {model} -> {exc}")
            continue
        if not r.ok:
            _err("Gemini", model, r)
            continue
        cands = r.json().get("candidates", [])
        if cands:
            parts = cands[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if text:
                return text
    return None


def rank_models(ids: list[str], prefs: list[str], bad: list[str]) -> list[str]:
    ids = [i for i in ids if not any(b in i.lower() for b in bad)]

    def score(i: str) -> int:
        for n, p in enumerate(prefs):
            if p in i.lower():
                return n
        return len(prefs)
    return sorted(ids, key=score)[:3]


def call_openai_style(provider: str, base: str, key: str, prefs: list[str], prompt: str,
                      free_only: bool = False) -> str | None:
    if not key:
        return None
    headers = {"Authorization": f"Bearer {key}"}
    lr = requests.get(f"{base}/models", headers=headers, timeout=30)
    if not lr.ok:
        _err(provider, "model-list", lr)
        return None
    ids = [m["id"] for m in lr.json().get("data", [])]
    if free_only:
        ids = [i for i in ids if i.endswith(":free")]
    models = rank_models(ids, prefs, ["whisper", "guard", "tts", "embed", "vision", "image", "audio", "safeguard"])
    for model in models:
        for json_mode in (True, False):
            payload = {
                "model": model,
                "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
                "temperature": 0.2,
            }
            if json_mode:
                payload["response_format"] = {"type": "json_object"}
            try:
                r = requests.post(f"{base}/chat/completions", headers=headers, json=payload, timeout=OTHER_TIMEOUT)
            except Exception as exc:
                print(f"[WARN] {provider} {model} -> {exc}")
                break
            if r.ok:
                try:
                    text = r.json()["choices"][0]["message"]["content"].strip()
                except Exception:
                    break
                if text:
                    return text
                break
            _err(provider, model, r)
            if r.status_code != 400:
                break
    return None


def generate(item: dict) -> tuple[dict | None, str | None]:
    prompt = build_prompt(item)
    env = os.environ.get
    providers = [
        ("groq", lambda: call_openai_style("Groq", "https://api.groq.com/openai/v1", env("GROQ_API_KEY", ""),
                                           ["llama-3.3-70b", "gpt-oss-120b", "70b", "gpt-oss-20b", "llama"], prompt)),
        ("openrouter", lambda: call_openai_style("OpenRouter", "https://openrouter.ai/api/v1",
                                                 env("OPENROUTER_API_KEY", ""),
                                                 ["llama-3.3-70b", "gpt-oss", "qwen", "gemma", "deepseek", "llama"],
                                                 prompt, free_only=True)),
        ("gemini", lambda: call_gemini(prompt, env("GEMINI_API_KEY", ""))),  # last: often overloaded
    ]
    for name, fn in providers:
        try:
            parsed = parse_json(fn())
            if parsed:
                return parsed, name
        except Exception as exc:
            print(f"[WARN] {name} failed for '{item['title'][:50]}': {exc}")
    return None, None


def release_seen(item: dict) -> None:
    """Draft failed: un-mark the story as seen so the collector can pick it up again next run."""
    seen = load_json(SEEN_PATH, {"seen_urls": [], "seen_titles": []})
    seen["seen_urls"] = [u for u in seen.get("seen_urls", []) if u != item["url"]]
    seen["seen_titles"] = [t for t in seen.get("seen_titles", []) if t != item["title"]]
    save_json(SEEN_PATH, seen)


def main() -> None:
    items = load_json(LATEST_PATH, {}).get("items", [])
    drafts = load_json(DRAFTS_PATH, {}).get("drafts", [])
    done = {d["id"] for d in drafts}

    for item in items:
        if item["id"] in done:
            continue
        parsed, provider = generate(item)
        if not parsed:
            print(f"[SKIP] No draft for: {item['title'][:60]} (will retry next run)")
            release_seen(item)
            continue
        drafts.append({
            "id": item["id"],
            "category": item["category"],
            "source": item["source"],
            "url": item["url"],
            "title_en": item["title"],
            "status": status_for(item),
            "sources_count": item.get("sources_count", 1),
            "provider": provider,
            "created_at": now_iso(),
            **parsed,
        })
        print(f"[OK] {item['category']}: {parsed['headline'][:50]} ({provider})")

    drafts = drafts[-60:]
    save_json(DRAFTS_PATH, {"generated_at": now_iso(), "count": len(drafts), "drafts": drafts})


if __name__ == "__main__":
    main()
