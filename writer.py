"""BAAYAN writer v2: judges usefulness, writes natural Bangla, validates facts, polishes.
Provider order: Gemini -> Groq -> OpenRouter (Gemini is the best of the three at Bangla)."""
import json
import os
import re
import sys
import time

import requests

from common import DRAFTS_PATH, LATEST_PATH, SEEN_PATH, load_json, now_iso, save_json

try:
    sys.stdout.reconfigure(line_buffering=True)  # log lines appear at once, even if the run is killed
except Exception:
    pass

TIMEOUT = 30  # max seconds for one AI request (shrinks when the story or run deadline is close)
STORY_SECONDS = int(os.environ.get("WRITER_STORY_SECONDS", "90"))  # hard cap for one story (all providers, retries, polish)
RUN_BUDGET_SECONDS = int(os.environ.get("WRITER_BUDGET_SECONDS", "420"))  # stop writing after 7 minutes
MAX_NEW_PER_RUN = 8  # at most 8 new stories per run (supply is ~22 drafts/day for 6 posts)
MAX_FAILS_IN_A_ROW = 3  # AI providers are down or out of quota: stop and retry next run
MIN_SCORE = 7  # usefulness 0-10; below this the story is skipped, not posted (raised from 6: ~30 drafts/day vs 6 posts/day)
RECENT_COUNT = 25  # last N headlines shown to the AI so it can skip repeats of the same story
LIMITS = {"headline": 90, "card_text": 190, "what": 320, "why": 320, "action": 260}


class OutOfTime(Exception):
    """The story or the whole run has used up its time."""


_END = {"run": float("inf"), "story": float("inf")}


def req_timeout() -> tuple:
    """Timeout for the next HTTP request. Raises OutOfTime when the story or run deadline is near."""
    left = min(_END["run"], _END["story"]) - time.time()
    if left < 4:
        raise OutOfTime()
    return (5, min(TIMEOUT, left))


FOCUS = {
    "AI": "Is it free or paid? What can a student or freelancer do with it? What do they need (account, phone, language)?",
    "Tech": "Price, who can buy/use it, what changes for a normal user, what they need to do.",
    "Business": "What changes in money, prices, jobs or startups for a young reader. Explain the one hard term, only if needed.",
    "Sports": "What is at stake: table position, title race, what the result changes, who the player/club is. Do not explain basic sports terms.",
    "Jobs": "Which roles or skills are affected and what a young Bangladeshi can do about it.",
}

SYSTEM_PROMPT = """You write for BAAYAN (বয়ান): Bangla news cards for young Bangladeshis (16-30) who care about tech, AI, business and sports.
After reading, the reader should think "good that I know this" or "I can use this today".

STEP 1 - JUDGE. Give "score" 0-10 for usefulness to this reader.
9-10: something they can use or do this week (free tool/model, price drop, new job skill, money change).
6-8: real news they would talk about with friends.
0-5: niche, gossip, foreign-only drama, or no clear value for them.
Shopping deals and discounts on consumer products in US stores (speakers, games, gadgets): score 0-3.
Sports gossip, coach or player arguments, social media fights: score 0-4.
If the RECENT list already has a story about the same event, product update or topic (even from another outlet or worded differently), return score 0 with skip_reason "duplicate". Exception: the article adds a genuinely NEW fact (a price, date, number or decision, for example a launch story and then a pricing story).
If score is below 7, return ONLY {"score": N, "skip_reason": "short English reason"}.

STEP 2 - WRITE (score 7+). Fields:
- headline (max 85 chars): who + did what + the number/effect that matters. No question mark, no emoji.
- card_text (max 180 chars): 1-2 short sentences shown on the image. Say what it means for the reader. Must add something the headline does not.
- what (max 300): 2-3 short sentences. What happened, with the key numbers.
- why (max 300): why a young Bangladeshi should care. Practical: cost, access, skill, money, what changes.
- action (max 250): one concrete thing they can do or watch for. Use "" if there is truly nothing. Empty is better than generic advice such as "watch the match", "follow the news", "check the website", "use a hashtag". Never give investment or buying advice (no "grab the opportunity", "invest now").

FACTS
- Use ONLY facts in the article text. Never invent numbers, dates, names, quotes, prices or Bangladesh availability.
- You may add a plain one-clause explanation of a hard term a 16-year-old may not know (inflation, IPO, tariff, open-source model). NEVER explain obvious things (a currency name, knockout round, what a club is).
- Bangladesh: mention it only if the article does. Otherwise give the angle that applies to any reader (free or paid, what you need, languages). Do not claim it works or is sold in Bangladesh unless stated.
- Rumor, plan or prediction: say so plainly ("প্রতিবেদন অনুযায়ী", "এখনো নিশ্চিত নয়").
- Neutral: no hype, no opinion, no clickbait, no emotional words, no framing by nationality or religion.
- The headline must say exactly what the article says. Never reverse or stretch it (if an update lets you set key A to act as key B, say that, not "key B was remapped"). State a cause as fact ONLY if the article states it; otherwise write "প্রতিবেদন অনুযায়ী" or "বলা হচ্ছে". Never add reasons, benefits or use cases the article does not mention.
- If you do not know something, LEAVE IT OUT. Never write filler such as "খবরে বলা হয়নি", "জানানো হয়নি", "প্রভাব পড়তে পারে", "এ বিষয়ে এখনো কিছু জানা যায়নি".

BANGLA STYLE
- Write like a smart Bangladeshi friend explaining it, in clear everyday Bangla. Not a word-for-word translation of English. Short sentences. Correct verb forms.
- Names of companies, products, apps, people, clubs, teams, leagues, tournaments, and job titles like CEO stay in English letters (Nvidia, Jensen Huang, OpenAI, Arsenal). Never spell them in Bangla letters.
- Suffix on an English name uses a hyphen: Nvidia-র, Jensen Huang-কে. The SUBJECT of a sentence takes no suffix: "Jansen অবসর নিলেন", never "Jansen-কে অবসর নিলেন".
- Religious and cultural terms stay in Bangla: রমজান, ঈদ, ইফতার (never Ramadan, Eid, Iftar). Suffixes on Bangla words are joined with no hyphen: চিনির, দামের (never চিনি-র). No space before %: ২২%.
- Correct spellings: বেড়েছে (never বাড়েছে), কমেছে, বেড়ে।
- Keep popular English words as people say them: AI, chip, app, free, startup, update, model, account.
- Counts, years and scores in Bengali digits (২-১, ২০২৭, ৫১%). Money as in the source ($830,000).
- Never convert units. Keep "million" and "billion" as মিলিয়ন and বিলিয়ন. Never turn them into লাখ or কোটি (a wrong conversion makes a false number). Use কোটি or লাখ only if the article itself uses taka crore or lakh.
- Do not put a suffix on every item in a list. Use "Docs, Sheets ও Slides", not "Docs-র, Sheets-র, Slides-র". Write "Dots agent", not "Dots-এজেন্ট".

Return ONLY valid JSON: {"score": 8, "headline": "...", "card_text": "...", "what": "...", "why": "...", "action": "..."}

EXAMPLES (style only, never reuse their facts)

Article: "OpenAI makes its new model free for all ChatGPT users. Students get higher message limits. Previously only paid subscribers could use it."
{"score": 9, "headline": "ChatGPT-তে সবার জন্য free হলো নতুন মডেল, শিক্ষার্থীরা পাবে বেশি লিমিট", "card_text": "আগে শুধু টাকা দিয়ে চালানো যেত। এখন free account-এই নতুন মডেল ব্যবহার করা যাবে।", "what": "OpenAI তাদের নতুন মডেল ChatGPT-র সব free ব্যবহারকারীর জন্য খুলে দিয়েছে। শিক্ষার্থীরা প্রতিদিন বেশি মেসেজ পাঠাতে পারবে।", "why": "এতদিন এই মডেল ব্যবহার করতে মাসিক subscription লাগত। এখন পড়াশোনা বা ফ্রিল্যান্সের কাজে খরচ ছাড়াই চেষ্টা করা যাবে।", "action": "ChatGPT-তে লগইন করে মডেলের তালিকা থেকে নতুন মডেলটি বেছে নিন।"}

Article: "Real Madrid beat Barcelona 3-2 in El Clasico on Sunday and now lead La Liga by four points."
{"score": 7, "headline": "Real Madrid ৩-২ গোলে Barcelona-কে হারিয়ে লা লিগায় চার পয়েন্টে এগিয়ে", "card_text": "El Clasico জিতে শিরোপার দৌড়ে Real Madrid এখন সামনে। ব্যবধান চার পয়েন্টের।", "what": "রোববার El Clasico-তে Real Madrid ৩-২ গোলে জিতেছে। জয়ের পর তারা Barcelona-র চেয়ে চার পয়েন্ট এগিয়ে।", "why": "লিগের শীর্ষ দুই দলের এই ব্যবধান শিরোপার লড়াইকে এখন Real Madrid-এর দিকে ঝুঁকিয়ে দিয়েছে।", "action": ""}

Article: "Seattle crossed line with wife insults, says 49ers player."
{"score": 2, "skip_reason": "player gossip, no value for Bangladeshi readers"}"""

POLISH_PROMPT = """You are the Bangla editor of BAAYAN. Below is a JSON draft. Rewrite ONLY the Bangla wording so it reads natural and fluent, like a smart Bangladeshi friend explaining it.
Fix grammar, verb forms, wrong suffixes (a sentence subject takes no -কে/-র suffix) and stiff translated phrasing.
Do NOT change any fact, number, name or meaning. Do not add information. Never convert million/billion into লাখ/কোটি. Keep English names in English letters with hyphen suffixes (Nvidia-র). Keep every length limit: headline 85, card_text 180, what 300, why 300, action 250 characters. Keep action empty if it is empty.
Return ONLY the same JSON shape: {"headline": "...", "card_text": "...", "what": "...", "why": "...", "action": "..."}"""

# ---------- status (decided by code, not AI) ----------
RUMOR_RE = re.compile(
    r"\b(rumou?rs?|reportedly|leaks?|leaked|in talks|close to|set to|expected to|sources say|"
    r"tipped|linked with|plans to|could|might)\b", re.I)
MAY_RE = re.compile(r"\bmay\b")
OFFICIAL_WORDS = ["official", "officially", "announce", "announces", "announced", "completes",
                  "completed", "confirm", "confirms", "confirmed", "unveil", "unveils"]
TRANSFER_RE = re.compile(r"\b(transfer|signing|signed|loan|joins?)\b|\bsigns?\b(?!\s+of\b)")
LIVE_RE = re.compile(r"\b(live|injury|injured|ruled out|doubt|breaking)\b")
RESULT_RE = re.compile(r"\d+\s*[-–]\s*\d+|\b(beat|beats|wins|defeat|defeats|draw|draws)\b")
FIRST_PARTY = {"OpenAI", "Google AI", "Anthropic"}
REPUTABLE = {"BBC", "BBC Sport", "BBC Cricket", "BBC Football", "CNBC", "TechCrunch", "The Verge",
             "Ars Technica", "ESPN", "The Daily Star", "TBS News", "Dhaka Tribune"}
DEVELOPING_RE = re.compile(r"\b(live updates?|developing|ongoing|breaking)\b")
TRUSTED_RESULTS = {"BBC Sport", "BBC Cricket", "BBC Football", "ESPN"}


def status_for(item: dict) -> str:
    title = f" {item['title'].lower()} "
    blob = f"{title} {item.get('summary', '')[:300].lower()} "
    cat = item["category"]
    if RUMOR_RE.search(item["title"]) or MAY_RE.search(item["title"]):
        return "অনিশ্চিত"
    if cat == "Sports" and TRANSFER_RE.search(title):
        return "নিশ্চিত" if any(w in blob for w in OFFICIAL_WORDS) else "অনিশ্চিত"
    if cat == "Sports" and LIVE_RE.search(title):
        return "আপডেট চলছে"
    if item.get("sources_count", 1) >= 2:
        return "নিশ্চিত"
    if cat == "Sports" and RESULT_RE.search(title) and item["source"] in TRUSTED_RESULTS:
        return "নিশ্চিত"
    if item["source"] in FIRST_PARTY:
        return "নিশ্চিত"
    if DEVELOPING_RE.search(title):
        return "আপডেট চলছে"
    if item["source"] in REPUTABLE:  # one reputable source reporting an announced fact = নিশ্চিত
        return "নিশ্চিত"
    return "আপডেট চলছে"


# ---------- validation ----------
FILLER = ["বলা হয়নি", "জানানো হয়নি", "জানা যায়নি", "উল্লেখ নেই", "প্রভাব পড়তে পারে", "এ বিষয়ে এখনো",
          "নির্দেশ করে", "গুরুত্বপূর্ণ ভূমিকা", "খবরে কিছু", "বিস্তারিত জানা"]
BANGLA_NAMES = ["নভিডিয়া", "অ্যাপল", "গুগল", "ওপেনএআই", "মাইক্রোসফট", "স্যামসাং", "টেসলা", "ফেসবুক",
                "ইউটিউব", "আমাজন", "ম্যানচেস্টার", "লিভারপুল", "আর্সেনাল", "চেলসি", "বার্সেলোনা",
                "রিয়াল মাদ্রিদ", "সিইও", "চ্যাটজিপিটি", "অ্যান্থ্রপিক", "ইলন মাস্ক"]
LATIN_CULTURAL = ["Ramadan", "Ramzan", "Eid ", "Iftar"]
BAD_SPELLINGS = {"বাড়েছ": "বেড়েছ"}
GENERIC_ACTION_RE = re.compile(r"নিয়মিত অনুসরণ|অনুসরণ করুন|নজর রাখুন|খবর দেখুন|সময়সূচি দেখে নিন")
BN_HYPHEN_RE = re.compile(r"[\u0980-\u09FF][-\u2011](র|এর|কে|এ|য়)(?![\u0980-\u09FF])")
PCT_SPACE_RE = re.compile(r"\d\s%")
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
FIELDS = ["headline", "card_text", "what", "why", "action"]


def numbers(text: str) -> set[str]:
    t = text.translate(BN_DIGITS).replace(",", "")
    out = set()
    for m in re.findall(r"\d+(?:\.\d+)?%?", t):
        raw = m.rstrip("%")
        if "." in raw or m.endswith("%") or float(raw) >= 11:
            out.add(raw)
    return out


def problems(d: dict, source_text: str) -> list[str]:
    out = []
    for f in ("headline", "card_text", "what", "why"):
        if not d.get(f):
            out.append(f"{f} is empty")
    for f, lim in LIMITS.items():
        if len(d.get(f, "")) > lim:
            out.append(f"{f} is {len(d[f])} chars, max {lim}")
    joined = " ".join(d.get(f, "") for f in FIELDS)
    for w in FILLER:
        if w in joined:
            out.append(f"remove filler phrase '{w}' (leave unknown things out)")
    for w in BANGLA_NAMES:
        if w in joined:
            out.append(f"'{w}' must be written in English letters")
    if "?" in d.get("headline", "") or "?" in d.get("card_text", "") or "?" in d.get("headline", "")[:0]:
        out.append("no question marks in headline or card_text")
    for w in LATIN_CULTURAL:
        if w in joined + " ":
            out.append("write রমজান / ঈদ / ইফতার in Bangla letters, never the English spelling")
            break
    for bad, good in BAD_SPELLINGS.items():
        if bad in joined:
            out.append(f"spelling: write {good}, not {bad}")
    if BN_HYPHEN_RE.search(joined):
        out.append("no hyphen before a suffix on a Bangla word (চিনির, not চিনি-র)")
    if PCT_SPACE_RE.search(joined.translate(BN_DIGITS)):
        out.append("no space before the % sign")
    if d.get("action") and GENERIC_ACTION_RE.search(d["action"]):
        out.append("action is generic advice; use an empty string instead")
    src = source_text.translate(BN_DIGITS).replace(",", "")
    for n in numbers(joined):
        if n not in src:
            out.append(f"number {n} is not in the article")
    if d.get("headline") and d.get("card_text") and (d["card_text"] in d["headline"] or d["headline"] in d["card_text"]):
        out.append("card_text repeats the headline")
    return out


def parse(text: str | None) -> dict | None:
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except Exception:
        return None
    return d if isinstance(d, dict) else None


def clean_fields(d: dict) -> dict:
    return {f: str(d.get(f, "") or "").strip() for f in FIELDS}


# ---------- providers ----------
def _err(provider: str, model: str, r) -> None:
    print(f"[WARN] {provider} {model} -> {r.status_code}: {r.text[:160].replace(chr(10), ' ')}")


def gemini_models(key: str) -> list[str]:
    found = []
    tmo = req_timeout()
    try:
        r = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={key}&pageSize=200", timeout=tmo)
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
    for n in [x for x in names if "lite" not in x][:2] + names[:3] + ["gemini-flash-latest"]:
        if n not in out:
            out.append(n)
    return out


def call_gemini(system: str, prompt: str, key: str) -> str | None:
    if not key:
        return None
    for model in gemini_models(key)[:3]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"},
        }
        tmo = req_timeout()
        try:
            r = requests.post(url, json=payload, timeout=tmo)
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


def call_openai_style(provider, base, key, prefs, system, prompt, free_only=False) -> str | None:
    if not key:
        return None
    headers = {"Authorization": f"Bearer {key}"}
    tmo = req_timeout()
    try:
        lr = requests.get(f"{base}/models", headers=headers, timeout=tmo)
    except Exception as exc:
        print(f"[WARN] {provider} model list -> {exc}")
        return None
    if not lr.ok:
        _err(provider, "model-list", lr)
        return None
    ids = [m["id"] for m in lr.json().get("data", [])]
    if free_only:
        ids = [i for i in ids if i.endswith(":free")]
    for model in rank_models(ids, prefs, ["whisper", "guard", "tts", "embed", "vision", "image", "audio", "safeguard"]):
        for json_mode in (True, False):
            payload = {"model": model, "temperature": 0.3,
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
            if json_mode:
                payload["response_format"] = {"type": "json_object"}
            tmo = req_timeout()
            try:
                r = requests.post(f"{base}/chat/completions", headers=headers, json=payload, timeout=tmo)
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


def providers(system: str, prompt: str) -> list[tuple[str, callable]]:
    env = os.environ.get
    return [
        ("gemini", lambda: call_gemini(system, prompt, env("GEMINI_API_KEY", ""))),
        ("groq", lambda: call_openai_style("Groq", "https://api.groq.com/openai/v1", env("GROQ_API_KEY", ""),
                                           ["llama-3.3-70b", "gpt-oss-120b", "70b", "llama"], system, prompt)),
        ("openrouter", lambda: call_openai_style("OpenRouter", "https://openrouter.ai/api/v1", env("OPENROUTER_API_KEY", ""),
                                                 ["llama-3.3-70b", "gpt-oss", "qwen", "gemma", "deepseek", "llama"],
                                                 system, prompt, free_only=True)),
    ]


def ask(system: str, prompt: str, first: str | None = None) -> tuple[dict | None, str | None]:
    plist = providers(system, prompt)
    if first:
        plist.sort(key=lambda p: p[0] != first)
    for name, fn in plist:
        try:
            d = parse(fn())
            if d:
                return d, name
        except OutOfTime:
            print("[WARN] story or run time is up, stopping AI calls for this story")
            return None, None
        except Exception as exc:
            print(f"[WARN] {name} failed: {exc}")
    return None, None


# ---------- drafting ----------
def build_prompt(item: dict, feedback: list[str] | None = None, recent: list[str] | None = None) -> str:
    text = item.get("text") or item.get("summary", "")
    p = (f"Category: {item['category']}\nSource: {item['source']}\nTitle: {item['title']}\n"
         f"Published: {item.get('published', '')}\n\nArticle text:\n{text[:3500]}\n\n"
         f"Angle for this category: {FOCUS.get(item['category'], FOCUS['Tech'])}")
    if recent:
        p += "\n\nRECENT (already posted or queued, skip duplicates of these):\n- " + "\n- ".join(recent)
    if feedback:
        p += "\n\nYour previous attempt was rejected. Fix these and return the JSON again:\n- " + "\n- ".join(feedback)
    return p


def draft(item: dict, recent: list[str] | None = None) -> tuple[dict | None, str | None, int | None, str]:
    """Returns (fields, provider, score, note). fields None = skipped or failed."""
    source_text = f"{item['title']} {item.get('text') or item.get('summary', '')}"
    feedback = None
    provider = None
    for attempt in range(2):
        d, provider = ask(SYSTEM_PROMPT, build_prompt(item, feedback, recent))
        if not d:
            return None, None, None, "failed"
        try:
            score = int(d.get("score", 0))
        except Exception:
            score = 0
        if score < MIN_SCORE:
            return None, provider, score, f"skip: {d.get('skip_reason', 'low value')}"
        fields = clean_fields(d)
        feedback = problems(fields, source_text)
        if not feedback:
            break
        print(f"[RETRY] {item['title'][:50]}: {feedback[:3]}")
    else:
        return None, provider, score, "failed validation"

    # polish pass: better Bangla, facts must stay identical
    polished, _ = ask(POLISH_PROMPT, json.dumps(fields, ensure_ascii=False), first=provider)
    if polished:
        pf = clean_fields(polished)
        if not problems(pf, source_text) and numbers(" ".join(pf.values())) == numbers(" ".join(fields.values())):
            fields = pf
    return fields, provider, score, "ok"


def release_seen(item: dict) -> None:
    seen = load_json(SEEN_PATH, {"seen_urls": [], "seen_titles": []})
    seen["seen_urls"] = [u for u in seen.get("seen_urls", []) if u != item["url"]]
    seen["seen_titles"] = [t for t in seen.get("seen_titles", []) if t != item["title"]]
    save_json(SEEN_PATH, seen)


def save_drafts(drafts: list) -> None:
    drafts = drafts[-60:]
    save_json(DRAFTS_PATH, {"generated_at": now_iso(), "count": len(drafts), "drafts": drafts})


def main() -> None:
    items = load_json(LATEST_PATH, {}).get("items", [])
    drafts = load_json(DRAFTS_PATH, {}).get("drafts", [])
    done = {d["id"] for d in drafts}
    todo = [i for i in items if i["id"] not in done]
    started = time.time()
    _END["run"] = started + RUN_BUDGET_SECONDS
    fails_in_a_row = 0
    handled = 0
    stopped = None
    for n, item in enumerate(todo):
        if handled >= MAX_NEW_PER_RUN:
            stopped = f"reached {MAX_NEW_PER_RUN} new stories for this run"
        elif time.time() - started > RUN_BUDGET_SECONDS:
            stopped = f"time budget of {RUN_BUDGET_SECONDS}s used"
        elif fails_in_a_row >= MAX_FAILS_IN_A_ROW:
            stopped = f"{MAX_FAILS_IN_A_ROW} AI failures in a row (providers down or out of quota)"
        if stopped:
            print(f"[STOP] {stopped}. Releasing {len(todo) - n} stories to retry next run.")
            for rest in todo[n:]:
                release_seen(rest)
            break
        handled += 1
        _END["story"] = time.time() + STORY_SECONDS
        recent = [d["headline"] for d in drafts[-RECENT_COUNT:]]
        fields, provider, score, note = draft(item, recent)
        if not fields:
            print(f"[{note.upper()[:12]}] {item['title'][:60]} (score={score})")
            if note == "failed":  # provider outage: retry next run. Skips/validation fails are final.
                fails_in_a_row += 1
                release_seen(item)
            else:
                fails_in_a_row = 0
            continue
        fails_in_a_row = 0
        drafts.append({
            "id": item["id"], "category": item["category"], "source": item["source"], "url": item["url"],
            "title_en": item["title"], "status": status_for(item), "sources_count": item.get("sources_count", 1),
            "provider": provider, "score": score, "created_at": now_iso(), **fields,
        })
        save_drafts(drafts)  # save after every story, so a killed run keeps its work
        print(f"[OK] {item['category']} score={score}: {fields['headline'][:50]} ({provider})")
    save_drafts(drafts)
    print(f"[DONE] {handled} stories handled in {int(time.time() - started)}s.")


if __name__ == "__main__":
    main()
