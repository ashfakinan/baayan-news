import json
import os
from datetime import datetime, timezone
import requests

INPUT_PATH = "data/latest_ai.json"
POOL_PATH = "data/pool_ai.json"
OUTPUT_PATH = "data/drafts_bangla.json"

SYSTEM_PROMPT = """You are a neutral, factual Bangla news writer for BAAYAN (বয়ান), a news platform for young Bangladeshis.
Follow these strict rules:
- Use ONLY the facts provided in the input item. Never invent facts, numbers, dates, quotes, or details.
- Write in clear, natural, neutral Bangla in your own words. No hype, no bias, no clickbait.
- Use this exact structure in Bangla:
  ১. শিরোনাম: <headline>
  ২. সংক্ষিপ্ত সারসংক্ষেপ:
     - <line 1>
     - <line 2>
     - <line 3>
  ৩. বিস্তারিত: <factual details based strictly on input>
  ৪. বাংলাদেশের শিক্ষার্থীদের জন্য অর্থ ও নিরাপদ ব্যবহার: <what this means for Bangladeshi students and how to use it safely, grounded only in the provided tech/AI facts without inventing external claims>
  ৫. সূত্র: <source name and URL>
- Return ONLY the Bangla article text."""


def build_user_prompt(item: dict) -> str:
    return (
        f"Category: {item.get('category', 'Tech/AI')}\n"
        f"Source: {item.get('source', '')}\n"
        f"Title: {item.get('title', '')}\n"
        f"Published: {item.get('published', '')}\n"
        f"Summary: {item.get('summary', '')}\n"
        f"URL: {item.get('url', '')}\n"
    )


def call_gemini(prompt: str, api_key: str) -> str | None:
    if not api_key:
        return None
    for model in ["gemini-2.5-flash", "gemini-2.0-flash"]:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
        resp = requests.post(url, json=payload, timeout=45)
        if resp.status_code in (429, 404):
            print(f"[WARN] Gemini model {model} returned {resp.status_code}, trying next...")
            continue
        resp.raise_for_status()
        data = resp.json()
        candidates = data.get("candidates", [])
        if not candidates:
            continue
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        if text:
            return text
    return None


def call_groq(prompt: str, api_key: str) -> str | None:
    if not api_key:
        return None
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=45)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"].strip()


def call_openrouter(prompt: str, api_key: str) -> str | None:
    if not api_key:
        return None
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "meta-llama/llama-3.3-70b-instruct:free",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=45)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"].strip()


def generate_bangla_article(item: dict) -> tuple[str | None, str | None]:
    prompt = build_user_prompt(item)
    providers = [
        ("gemini", lambda: call_gemini(prompt, os.environ.get("GEMINI_API_KEY", ""))),
        ("groq", lambda: call_groq(prompt, os.environ.get("GROQ_API_KEY", ""))),
        ("openrouter", lambda: call_openrouter(prompt, os.environ.get("OPENROUTER_API_KEY", ""))),
    ]
    for name, fn in providers:
        try:
            out = fn()
            if out:
                return out, name
        except Exception as exc:
            print(f"[WARN] Provider {name} failed for '{item.get('title', '')}': {exc}")
    return None, None


def load_existing_drafts(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("drafts", [])
    except Exception:
        return []


def load_items_from_file(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f).get("items", [])
    except Exception:
        return []


def main() -> None:
    force_rewrite = os.environ.get("FORCE_REWRITE", "false").strip().lower() == "true"
    items = load_items_from_file(INPUT_PATH)
    if not items and force_rewrite:
        items = load_items_from_file(POOL_PATH)

    existing = load_existing_drafts(OUTPUT_PATH)
    by_url = {d.get("url"): d for d in existing if d.get("url")}

    for item in items:
        url = item.get("url", "")
        if not url:
            continue
        if (url in by_url) and not force_rewrite:
            continue
        article_bn, provider = generate_bangla_article(item)
        if article_bn:
            by_url[url] = {
                "category": item.get("category", "Tech/AI"),
                "source": item.get("source", ""),
                "url": url,
                "title_en": item.get("title", ""),
                "provider": provider,
                "article_bn": article_bn,
            }

    drafts = list(by_url.values())[-25:]
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(drafts),
        "drafts": drafts,
    }
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"Total saved Bangla drafts: {len(drafts)}")


if __name__ == "__main__":
    main()
