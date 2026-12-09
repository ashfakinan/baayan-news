"""BAAYAN writer v6: Gemini only (two API keys, remembers which model works, skips dead models). Judges usefulness, writes natural Bangla, validates facts, polishes.
Trial rules (Day 3, v5 adds a second Gemini key and a 503 retry): no Groq/OpenRouter fallback, action is always empty, no relative time words in
headline/card_text, money digits stay Latin as in the source, unresolved-outcome headlines get "আপডেট চলছে".
On its first run it also purges the old queue (idempotent, safe to run every time)."""
import json
import os
import re
import sys
import time

import requests

from common import DRAFTS_PATH, LATEST_PATH, POSTED_PATH, SEEN_PATH, load_json, now_iso, save_json

try:
    sys.stdout.reconfigure(line_buffering=True)  # log lines appear at once, even if the run is killed
except Exception:
    pass

TIMEOUT = 25  # max seconds for one AI request (shrinks when the story or run deadline is close)
STORY_SECONDS = int(os.environ.get("WRITER_STORY_SECONDS", "120"))  # hard cap for one story (all keys, retries, polish)
RUN_BUDGET_SECONDS = int(os.environ.get("WRITER_BUDGET_SECONDS", "480"))  # stop writing after 8 minutes (the workflow step allows 10)
MAX_NEW_PER_RUN = 10  # at most 10 new stories per run (supply is ~22 drafts/day for 6 posts)
MAX_FAILS_IN_A_ROW = 3  # Gemini is down or out of quota: stop and retry next run (stories are released)
POLISH = os.environ.get("WRITER_POLISH", "1") == "1"  # 1 = extra Gemini call per story for better Bangla
MIN_SCORE = 7  # usefulness 0-10; below this the story is skipped, not posted (raised from 6: ~30 drafts/day vs 6 posts/day)
RECENT_COUNT = 25  # last N headlines shown to the AI so it can skip repeats of the same story
LIMITS = {"headline": 90, "card_text": 190, "what": 320, "why": 320}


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
    "AI": "Is it free or paid? What does it do? What does it need (account, phone, language), only if the article says so?",
    "Tech": "Price, who can buy/use it, what changes for a normal user.",
    "Business": "What changes in money, prices, jobs or startups for a young reader. Explain the one hard term, only if needed.",
    "Sports": "What is at stake: table position, title race, what the result changes, who the player/club is. Do not explain basic sports terms.",
    "Jobs": "Which roles or skills are affected and what changes for them.",
}

SYSTEM_PROMPT = """You write for BAAYAN (বয়ান): Bangla news cards for young Bangladeshis (16-30) who care about tech, AI, business and sports.
After reading, the reader should think "good that I know this".

STEP 1 - JUDGE. Give "score" 0-10 for usefulness to this reader.
9-10: something that directly affects them this week (free tool/model, price drop, new job skill, money change).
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
- why (max 300): why this matters, using ONLY consequences the article states or that follow directly from its numbers (cost, access, skill, money, what changes). Never invent a benefit, use case or promotion.
- action: ALWAYS an empty string "". Never tell the reader what to do. No advice, no "you can", no "try", no "check", no buying or investing tips.

FACTS
- Use ONLY facts in the article text. Never invent numbers, dates, names, quotes, prices or Bangladesh availability.
- You may add a plain one-clause explanation of a hard term a 16-year-old may not know (inflation, IPO, tariff, open-source model). NEVER explain obvious things (a currency name, knockout round, what a club is).
- Bangladesh: mention it only if the article does. Otherwise give the angle that applies to any reader (free or paid, what you need, languages). Do not claim it works or is sold in Bangladesh unless stated.
- No relative time words in headline or card_text: never আজ, আজই, আজকের, আগামীকাল, গতকাল, কাল, পরশু, today, tomorrow, yesterday, tonight. Use the real date or weekday from the article, or leave time out.
- If the outcome is still unresolved (visa pending, deal stuck, decision not made), the headline must say so with a word like অনিশ্চিত or আটকে. Never state it as settled.
- Do not use an English phrase where a plain Bangla word works. English stays only for names and the popular tech words listed below.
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
- Counts, years and scores in Bengali digits (২-১, ২০২৭, ৫১%). Money keeps the source's currency sign and Latin digits exactly ($830,000, $245.19 মিলিয়ন, €26 মিলিয়ন, Tk 125.95). Never write money in Bengali digits.
- A change from one level to another: write "৬৫% থেকে ৮৫%" (from-to). Never write a bare "৮৫% বাড়ানো" when 85% is the new level, not the increase.
- Never convert units. Keep "million" and "billion" as মিলিয়ন and বিলিয়ন. Never turn them into লাখ or কোটি (a wrong conversion makes a false number). Use কোটি or লাখ only if the article itself uses taka crore or lakh.
- Do not put a suffix on every item in a list. Use "Docs, Sheets ও Slides", not "Docs-র, Sheets-র, Slides-র". Write "Dots agent", not "Dots-এজেন্ট".

Return ONLY valid JSON: {"score": 8, "headline": "...", "card_text": "...", "what": "...", "why": "...", "action": ""}

EXAMPLES (style only, never reuse their facts)

Article: "OpenAI makes its new model free for all ChatGPT users. Students get higher message limits. Previously only paid subscribers could use it."
{"score": 9, "headline": "ChatGPT-তে সবার জন্য free হলো নতুন মডেল, শিক্ষার্থীরা পাবে বেশি লিমিট", "card_text": "আগে শুধু টাকা দিয়ে চালানো যেত। এখন free account-এই নতুন মডেল ব্যবহার করা যাবে।", "what": "OpenAI তাদের নতুন মডেল ChatGPT-র সব free ব্যবহারকারীর জন্য খুলে দিয়েছে। শিক্ষার্থীরা প্রতিদিন বেশি মেসেজ পাঠাতে পারবে।", "why": "এতদিন এই মডেল ব্যবহার করতে মাসিক subscription লাগত। এখন free account-এই তা পাওয়া যাবে।", "action": ""}

Article: "Real Madrid beat Barcelona 3-2 in El Clasico on Sunday and now lead La Liga by four points."
{"score": 7, "headline": "Real Madrid ৩-২ গোলে Barcelona-কে হারিয়ে লা লিগায় চার পয়েন্টে এগিয়ে", "card_text": "El Clasico জিতে শিরোপার দৌড়ে Real Madrid এখন সামনে। ব্যবধান চার পয়েন্টের।", "what": "রোববার El Clasico-তে Real Madrid ৩-২ গোলে জিতেছে। জয়ের পর তারা Barcelona-র চেয়ে চার পয়েন্ট এগিয়ে।", "why": "লিগের শীর্ষ দুই দলের এই ব্যবধান শিরোপার লড়াইকে এখন Real Madrid-এর দিকে ঝুঁকিয়ে দিয়েছে।", "action": ""}

Article: "Seattle crossed line with wife insults, says 49ers player."
{"score": 2, "skip_reason": "player gossip, no value for Bangladeshi readers"}"""

POLISH_PROMPT = """You are the Bangla editor of BAAYAN. Below is a JSON draft. Rewrite ONLY the Bangla wording so it reads natural and fluent, like a smart Bangladeshi friend explaining it.
Fix grammar, verb forms, wrong suffixes (a sentence subject takes no -কে/-র suffix) and stiff translated phrasing.
Do NOT change any fact, number, name or meaning. Do not add information. Never convert million/billion into লাখ/কোটি. Keep English names in English letters with hyphen suffixes (Nvidia-র). Keep every length limit: headline 85, card_text 180, what 300, why 300 characters. Keep action as an empty string. Do not add relative time words (আজ, আগামীকাল, গতকাল). Keep money in Latin digits with its currency sign.
Return ONLY the same JSON shape: {"headline": "...", "card_text": "...", "what": "...", "why": "...", "action": ""}"""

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
# Bangla headline says the outcome is not settled -> label must be "আপডেট চলছে", never "নিশ্চিত"
UNRESOLVED_RE = re.compile(
    r"অনিশ্চিত|অনিশ্চয়তা|আটকে|আটকা|ঝুলে|ঝুলছে|জটিলতা|অমীমাংসিত|"
    r"এখনো\s*(?:নিশ্চিত নয়|সিদ্ধান্ত হয়নি|ঠিক হয়নি|চূড়ান্ত নয়|পায়নি|পাননি)")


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


def final_status(item: dict, headline: str) -> str:
    s = status_for(item)
    if s == "নিশ্চিত" and UNRESOLVED_RE.search(headline):
        return "আপডেট চলছে"
    return s


# ---------- validation ----------
FILLER = ["বলা হয়নি", "জানানো হয়নি", "জানা যায়নি", "উল্লেখ নেই", "প্রভাব পড়তে পারে", "এ বিষয়ে এখনো",
          "নির্দেশ করে", "গুরুত্বপূর্ণ ভূমিকা", "খবরে কিছু", "বিস্তারিত জানা"]
BANGLA_NAMES = ["নভিডিয়া", "অ্যাপল", "গুগল", "ওপেনএআই", "মাইক্রোসফট", "স্যামসাং", "টেসলা", "ফেসবুক",
                "ইউটিউব", "আমাজন", "ম্যানচেস্টার", "লিভারপুল", "আর্সেনাল", "চেলসি", "বার্সেলোনা",
                "রিয়াল মাদ্রিদ", "সিইও", "চ্যাটজিপিটি", "অ্যান্থ্রপিক", "ইলন মাস্ক"]
LATIN_CULTURAL = ["Ramadan", "Ramzan", "Eid ", "Iftar"]
BAD_SPELLINGS = {"বাড়েছ": "বেড়েছ"}
BN_HYPHEN_RE = re.compile(r"[\u0980-\u09FF][-\u2011](র|এর|কে|এ|য়)(?![\u0980-\u09FF])")
PCT_SPACE_RE = re.compile(r"\d\s%")
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
FIELDS = ["headline", "card_text", "what", "why", "action"]
# relative time words are banned in headline and card_text (a post must stay true when read later)
REL_TIME_RE = re.compile(
    r"(?<![\u0980-\u09FF])(?:আজ|আজই|আজকে|আজকের|আজকাল|আগামীকাল|আগামীকালই|আগামীকালের|গতকাল|গতকালের|"
    r"কাল|কালকে|পরশু|গতরাত|গতরাতে|আজরাতে)(?![\u0980-\u09FF])"
    r"|\b(?:today|tomorrow|yesterday|tonight)\b", re.I)
# money must keep Latin digits next to its currency sign, as in the source
MONEY_BN_RE = re.compile(r"(?:[$€£¥৳]|\bTk\.?|\bBDT\b|\bUSD\b|\bEUR\b)\s?[০-৯]")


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
    if "?" in d.get("headline", "") or "?" in d.get("card_text", ""):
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
    for f in ("headline", "card_text"):
        m = REL_TIME_RE.search(d.get(f, ""))
        if m:
            out.append(f"{f} has the relative time word '{m.group(0)}': use the real date/weekday or remove it")
    if MONEY_BN_RE.search(joined):
        out.append("money must use Latin digits with the source's currency sign ($245.19, €26, Tk 125.95), not Bengali digits")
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
    out = {f: str(d.get(f, "") or "").strip() for f in FIELDS}
    out["action"] = ""  # trial rule: cards never carry an action line
    return out


# ---------- Gemini (the only provider, up to two keys) ----------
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


_MODELS: list[str] = []  # model list is fetched once per run, not once per call
_DEAD_KEYS: set[int] = set()  # keys that are out of quota for the rest of this run
_GOOD: list = [None]  # the model that answered last: it is tried first from then on
_BAD: dict = {}  # model -> timeouts/503s this run; a model with 2 or more is tried last


def ordered_models() -> list[str]:
    ms = sorted(_MODELS, key=lambda m: (_BAD.get(m, 0) >= 2, _MODELS.index(m)))
    g = _GOOD[0]
    if g in ms and _BAD.get(g, 0) < 2:
        ms.remove(g)
        ms.insert(0, g)
    return ms


def gemini_keys() -> list[tuple[int, str]]:
    keys = []
    for n, name in enumerate(("GEMINI_API_KEY", "GEMINI_API_KEY_2"), start=1):
        k = os.environ.get(name, "").strip()
        if k and k not in [x for _, x in keys]:
            keys.append((n, k))
    return keys


def call_gemini(system: str, prompt: str) -> str | None:
    keys = gemini_keys()
    if not keys:
        print("[WARN] GEMINI_API_KEY is missing")
        return None
    if not _MODELS:
        _MODELS.extend(gemini_models(keys[0][1])[:4])
    payload = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"},
    }
    for kn, key in keys:
        if kn in _DEAD_KEYS:
            continue
        quota_hits = 0
        tried = 0
        for model in ordered_models():
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
            for attempt in range(2):  # a 503 ("high demand") gets one retry after a short wait
                tmo = req_timeout()
                try:
                    r = requests.post(url, json=payload, timeout=tmo)
                except OutOfTime:
                    raise
                except Exception as exc:
                    print(f"[WARN] Gemini key{kn} {model} -> {exc}")
                    _BAD[model] = _BAD.get(model, 0) + 1
                    break
                if r.ok:
                    cands = r.json().get("candidates", [])
                    if cands:
                        parts = cands[0].get("content", {}).get("parts", [])
                        text = "".join(p.get("text", "") for p in parts).strip()
                        if text:
                            _GOOD[0] = model
                            _BAD[model] = 0
                            return text
                    break
                print(f"[WARN] Gemini key{kn} {model} -> {r.status_code}: {r.text[:120].replace(chr(10), ' ')}")
                if r.status_code == 503:
                    _BAD[model] = _BAD.get(model, 0) + 1
                    # one short retry, only for a model that has not been failing in this run
                    if attempt == 0 and _BAD[model] == 1 and min(_END["run"], _END["story"]) - time.time() > 15:
                        time.sleep(4)
                        continue
                if r.status_code == 429:
                    quota_hits += 1
                break
            tried += 1
        if tried and quota_hits >= tried:
            _DEAD_KEYS.add(kn)
            print(f"[KEY] key{kn} is out of quota for this run, skipping it from now on")
    return None


def ask(system: str, prompt: str) -> dict | None:
    """Gemini only. None = Gemini is down/out of quota/out of time: the caller skips and releases the story."""
    try:
        return parse(call_gemini(system, prompt))
    except OutOfTime:
        print("[WARN] story or run time is up, stopping AI calls for this story")
    except Exception as exc:
        print(f"[WARN] Gemini failed: {exc}")
    return None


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
    score = 0
    for attempt in range(2):
        d = ask(SYSTEM_PROMPT, build_prompt(item, feedback, recent))
        if not d:
            return None, None, None, "failed"
        try:
            score = int(d.get("score", 0))
        except Exception:
            score = 0
        if score < MIN_SCORE:
            return None, "gemini", score, f"skip: {d.get('skip_reason', 'low value')}"
        fields = clean_fields(d)
        feedback = problems(fields, source_text)
        if not feedback:
            break
        print(f"[RETRY] {item['title'][:50]}: {feedback[:3]}")
    else:
        return None, "gemini", score, "failed validation"

    # polish pass: better Bangla, facts must stay identical (if Gemini is down here, keep the unpolished draft)
    if POLISH:
        polished = ask(POLISH_PROMPT, json.dumps(fields, ensure_ascii=False))
        if polished:
            pf = clean_fields(polished)
            if not problems(pf, source_text) and numbers(" ".join(pf.values())) == numbers(" ".join(fields.values())):
                fields = pf
    return fields, "gemini", score, "ok"


def release_seen(item: dict) -> None:
    seen = load_json(SEEN_PATH, {"seen_urls": [], "seen_titles": []})
    seen["seen_urls"] = [u for u in seen.get("seen_urls", []) if u != item["url"]]
    seen["seen_titles"] = [t for t in seen.get("seen_titles", []) if t != item["title"]]
    save_json(SEEN_PATH, seen)


def save_drafts(drafts: list) -> None:
    drafts = drafts[-60:]
    save_json(DRAFTS_PATH, {"generated_at": now_iso(), "count": len(drafts), "drafts": drafts})


# ---------- one-time queue purge (Day 3 audit; safe to run every time) ----------
# Unposted drafts are removed if written by Groq/OpenRouter or if they failed the audit.
# Already-posted drafts are never touched. Kept drafts get an empty action and the corrected status.
REMOVE_IDS = {
    "4dafd80f5e",  # India/Gambhir: opinion and feud, headline stretches the article
    "8b74ab21a9",  # Android 17: broken Bangla headline, label contradicts it
    "4dbdfaaab6",  # Perplexity: headline implies a week-long attack the source does not say
    "cc1f9018dd",  # Gemini API: niche developer story, English phrase in headline
    "db6cc05b77",  # Spotify Audio Twin: near-duplicate of 7db609614a
}
STATUS_FIX = {
    "f738488548": "নিশ্চিত",   # Bangladesh Bank auction, Daily Star
    "179f3baca0": "নিশ্চিত",   # Amazon AI toy rules, Ars Technica
    "f8314fc637": "নিশ্চিত",   # Trade Organisations Rules 2026, Daily Star
    "130b8dddd7": "অনিশ্চিত",  # Endrick loan: rumor
}


def purge_queue(drafts: list) -> list:
    posted = load_json(POSTED_PATH, {})
    kept, removed = [], 0
    for d in drafts:
        if d["id"] in posted:
            kept.append(d)
            continue
        if d.get("provider") != "gemini" or d["id"] in REMOVE_IDS:
            removed += 1
            continue
        d["action"] = ""
        if d["id"] in STATUS_FIX:
            d["status"] = STATUS_FIX[d["id"]]
        kept.append(d)
    if removed:
        print(f"[PURGE] removed {removed} unposted drafts, {len(kept)} remain")
    return kept


def main() -> None:
    items = load_json(LATEST_PATH, {}).get("items", [])
    drafts = purge_queue(load_json(DRAFTS_PATH, {}).get("drafts", []))
    save_drafts(drafts)
    done = {d["id"] for d in drafts}
    todo = [i for i in items if i["id"] not in done]
    started = time.time()
    _END["run"] = started + RUN_BUDGET_SECONDS
    print(f"[KEYS] {len(gemini_keys())} Gemini key(s) available")
    fails_in_a_row = 0
    handled = 0
    stopped = None
    for n, item in enumerate(todo):
        if handled >= MAX_NEW_PER_RUN:
            stopped = f"reached {MAX_NEW_PER_RUN} new stories for this run"
        elif time.time() - started > RUN_BUDGET_SECONDS:
            stopped = f"time budget of {RUN_BUDGET_SECONDS}s used"
        elif fails_in_a_row >= MAX_FAILS_IN_A_ROW:
            stopped = f"{MAX_FAILS_IN_A_ROW} Gemini failures in a row (down or out of quota)"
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
            if note == "failed":  # Gemini outage: release the story, retry next run. Skips/validation fails are final.
                fails_in_a_row += 1
                release_seen(item)
            else:
                fails_in_a_row = 0
            continue
        fails_in_a_row = 0
        drafts.append({
            "id": item["id"], "category": item["category"], "source": item["source"], "url": item["url"],
            "title_en": item["title"], "status": final_status(item, fields["headline"]),
            "sources_count": item.get("sources_count", 1),
            "provider": provider, "score": score, "created_at": now_iso(), **fields,
        })
        save_drafts(drafts)  # save after every story, so a killed run keeps its work
        print(f"[OK] {item['category']} score={score}: {fields['headline'][:50]} ({provider})")
    save_drafts(drafts)
    print(f"[DONE] {handled} stories handled in {int(time.time() - started)}s, {len(drafts)} drafts in file.")


if __name__ == "__main__":
    main()
