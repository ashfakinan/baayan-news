"""Writes neutral Bangla drafts. Fallback order: Gemini -> Groq -> OpenRouter."""
import json
import os
import re

import requests

from common import DRAFTS_PATH, LATEST_PATH, load_json, now_iso, save_json

RELEVANCE_HINT = {
    "AI": "এই খবর বাংলাদেশের শিক্ষার্থী বা তরুণদের জন্য কী অর্থ বহন করে, এবং নিরাপদ ব্যবহারের দিক",
    "Tech": "এই খবর বাংলাদেশের তরুণ ব্যবহারকারীদের জন্য কী অর্থ বহন করে",
    "Business": "এই খবর বাংলাদেশের তরুণ উদ্যোক্তা বা পাঠকদের জন্য কী অর্থ বহন করতে পারে",
    "Sports": "বাংলাদেশের দর্শকদের জন্য প্রাসঙ্গিক দিক (বাংলাদেশ সংশ্লিষ্ট না হলে খালি রাখুন)",
}

SYSTEM_PROMPT = """You are a neutral, factual Bangla news writer for BAAYAN (বয়ান), a news platform for young Bangladeshis.
Strict rules:
- Use ONLY facts in the input. Never invent facts, numbers, dates, quotes or details.
- Natural, neutral Bangla in your own words. No hype, no bias, no clickbait, no opinions.
- Keep common English tech words (AI, chip, startup) as they are.
- If the input is a rumor, report or prediction, say so clearly in the text.
Return ONLY valid JSON with these keys:
{"headline": "Bangla headline, max 80 characters",
 "bullets": ["short Bangla line", "short Bangla line", "short Bangla line"],
 "details": "2-4 Bangla sentences, strictly from the input",
 "relevance": "1-2 Bangla sentences as asked, grounded only in the input; empty string if no honest connection"}"""

RUMOR_WORDS = ["rumor", "rumour", "reportedly", "leak", "report says", "reports say",
               "expected to", "could", "may ", "might", "plans to", "in talks", "sources"]


def build_prompt(item: dict) -> str:
    return (
        f"Category: {item['category']}\nSource: {item['source']}\nTitle: {item['title']}\n"
        f"Published: {item.get('published', '')}\nSummary: {item.get('summary', '')}\n\n"
        f"relevance field should cover: {RELEVANCE_HINT[item['category']]}"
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
    bullets = [str(b).strip() for b in d.get("bullets", []) if str(b).strip()][:3]
    headline = str(d.get("headline", "")).strip()
    if not headline or not bullets:
        return None
    return {
        "headline": headline[:100],
        "bullets": bullets,
        "details": str(d.get("details", "")).strip(),
        "relevance": str(d.get("relevance", "")).strip(),
    }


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
    # gemini-4-hydrogen (released Nov 2026) first, then newest discovered, then alias
    out = []
    for n in ["gemini-4-hydrogen"] + names[:3] + ["gemini-flash-latest"]:
        if n not in out:
            out.append(n)
    return out


def call_gemini(prompt: str, key: str) -> str | None:
    if not key:
        return None
    for model in gemini_models(key):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        }
        r = requests.post(url, json=payload, timeout=90)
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
            r = requests.post(f"{base}/chat/completions", headers=headers, json=payload, timeout=90)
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
        ("gemini", lambda: call_gemini(prompt, env("GEMINI_API_KEY", ""))),
        ("groq", lambda: call_openai_style("Groq", "https://api.groq.com/openai/v1", env("GROQ_API_KEY", ""),
                                           ["llama-3.3-70b", "gpt-oss-120b", "70b", "gpt-oss-20b", "llama"], prompt)),
        ("openrouter", lambda: call_openai_style("OpenRouter", "https://openrouter.ai/api/v1",
                                                 env("OPENROUTER_API_KEY", ""),
                                                 ["llama-3.3-70b", "gpt-oss", "qwen", "gemma", "deepseek", "llama"],
                                                 prompt, free_only=True)),
    ]
    for name, fn in providers:
        try:
            parsed = parse_json(fn())
            if parsed:
                return parsed, name
        except Exception as exc:
            print(f"[WARN] {name} failed for '{item['title'][:50]}': {exc}")
    return None, None


def status_for(item: dict) -> str:
    low = f" {item['title'].lower()} "
    return "অনিশ্চিত" if any(w in low for w in RUMOR_WORDS) else "নিশ্চিত"


def main() -> None:
    items = load_json(LATEST_PATH, {}).get("items", [])
    drafts = load_json(DRAFTS_PATH, {}).get("drafts", [])
    done = {d["id"] for d in drafts}

    for item in items:
        if item["id"] in done:
            continue
        parsed, provider = generate(item)
        if not parsed:
            print(f"[SKIP] No draft for: {item['title'][:60]}")
            continue
        drafts.append({
            "id": item["id"],
            "category": item["category"],
            "source": item["source"],
            "url": item["url"],
            "title_en": item["title"],
            "status": status_for(item),
            "provider": provider,
            "created_at": now_iso(),
            **parsed,
        })
        print(f"[OK] {item['category']}: {parsed['headline'][:50]} ({provider})")

    drafts = drafts[-60:]
    save_json(DRAFTS_PATH, {"generated_at": now_iso(), "count": len(drafts), "drafts": drafts})


if __name__ == "__main__":
    main()
