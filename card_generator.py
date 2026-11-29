import html
import json
import os
import re
from playwright.sync_api import sync_playwright

DRAFTS_PATH = "data/drafts_bangla.json"
CARDS_DIR = "cards"


def extract_field(article_bn: str, label: str, fallback: str) -> str:
    pattern = rf"{re.escape(label)}\s*:\s*(.+)"
    match = re.search(pattern, article_bn or "")
    if match:
        return match.group(1).strip().splitlines()[0].strip()
    return fallback


def build_card_html(
    category: str,
    headline: str,
    summary_line: str,
    source: str,
    status_label: str = "নিশ্চিত",
    dark: bool = False,
) -> str:
    bg = "#1C2440" if dark else "#F8F6F2"
    hl_color = "#FFFFFF" if dark else "#1C2440"
    body_color = "rgba(255,255,255,0.68)" if dark else "#6B7280"
    wm_color = "#FFFFFF" if dark else "#1C2440"
    meta_color = "rgba(255,255,255,0.45)" if dark else "#9CA3AF"
    border_color = "rgba(255,255,255,0.12)" if dark else "#E5E1D8"
    symbol_color = "#FFFFFF" if dark else "#2B5FAA"
    echo_opacity = "0.055" if dark else "0.07"
    echo_pos = "left:-160px;top:-100px;" if dark else "right:-160px;bottom:-100px;"

    cat_safe = html.escape(category or "TECH/AI")
    hl_safe = html.escape(headline or "বয়ান আপডেট")
    sum_safe = html.escape(summary_line or "")
    src_safe = html.escape(f"সূত্র: {source}" if source else "BAAYAN · বয়ান")
    st_safe = html.escape(status_label)

    lines = [
        "<!DOCTYPE html>",
        "<html lang=\"bn\">",
        "<head>",
        "<meta charset=\"UTF-8\">",
        "<style>",
        "@import url('https://fonts.googleapis.com/css2?family=Syne:wght@800&family=Bricolage+Grotesque:wght@400;500;600&family=Noto+Sans+Bengali:wght@400;600;700;800&display=swap');",
        "*{box-sizing:border-box;margin:0;padding:0}",
        "body{width:1080px;height:1080px;background:" + bg + ";font-family:'Noto Sans Bengali','Bricolage Grotesque',sans-serif;position:relative;overflow:hidden;padding:76px 82px;display:flex;flex-direction:column;justify-content:space-between}",
        ".echo{position:absolute;" + echo_pos + "width:780px;opacity:" + echo_opacity + ";pointer-events:none}",
        ".top-row{display:flex;justify-content:space-between;align-items:center;position:relative;z-index:2}",
        ".left-tags{display:flex;align-items:center;gap:14px}",
        ".cat-wrap{display:flex;align-items:center;gap:12px}",
        ".cat-dot{width:14px;height:14px;border-radius:50%;background:#E8900A}",
        ".cat-text{font-family:'Syne','Noto Sans Bengali',sans-serif;font-size:22px;font-weight:800;letter-spacing:0.08em;text-transform:uppercase;color:#E8900A}",
        ".status-pill{font-size:18px;font-weight:700;color:#2B5FAA;background:rgba(43,95,170,0.12);padding:6px 16px;border-radius:999px}",
        ".middle{position:relative;z-index:2;display:flex;flex-direction:column;gap:32px;margin:auto 0}",
        ".headline{font-size:62px;font-weight:800;line-height:1.22;color:" + hl_color + ";max-width:916px}",
        ".summary{font-size:28px;font-weight:400;line-height:1.55;color:" + body_color + ";max-width:880px}",
        ".bottom{position:relative;z-index:2;padding-top:28px;border-top:2px solid " + border_color + ";display:flex;justify-content:space-between;align-items:center}",
        ".brand-row{display:flex;align-items:center;gap:14px}",
        ".wm{font-family:'Syne','Noto Sans Bengali',sans-serif;font-size:24px;font-weight:800;letter-spacing:5px;color:" + wm_color + "}",
        ".source{font-size:20px;font-weight:500;color:" + meta_color + "}",
        "</style>",
        "</head>",
        "<body>",
        "<svg class=\"echo\" viewBox=\"0 0 200 136\" fill=\"none\"><path d=\"M 8,124 A 92,92 0 0,1 76,33\" stroke=\"" + symbol_color + "\" stroke-width=\"7.5\" stroke-linecap=\"round\"/><path d=\"M 124,33 A 92,92 0 0,1 192,124\" stroke=\"" + symbol_color + "\" stroke-width=\"7.5\" stroke-linecap=\"round\"/><circle cx=\"100\" cy=\"27\" r=\"13.5\" fill=\"" + symbol_color + "\"/></svg>",
        "<div class=\"top-row\"><div class=\"left-tags\"><div class=\"cat-wrap\"><div class=\"cat-dot\"></div>",
        "<div class=\"cat-text\">" + cat_safe + "</div></div><div class=\"status-pill\">" + st_safe + "</div></div>",
        "<svg width=\"48\" viewBox=\"0 0 200 136\" fill=\"none\"><path d=\"M 8,124 A 92,92 0 0,1 76,33\" stroke=\"" + symbol_color + "\" stroke-width=\"10\" stroke-linecap=\"round\"/><path d=\"M 124,33 A 92,92 0 0,1 192,124\" stroke=\"" + symbol_color + "\" stroke-width=\"10\" stroke-linecap=\"round\"/><circle cx=\"100\" cy=\"27\" r=\"14\" fill=\"" + symbol_color + "\"/></svg></div>",
        "<div class=\"middle\"><div class=\"headline\">" + hl_safe + "</div><div class=\"summary\">" + sum_safe + "</div></div>",
        "<div class=\"bottom\"><div class=\"brand-row\"><svg width=\"34\" viewBox=\"0 0 200 136\" fill=\"none\"><path d=\"M 8,124 A 92,92 0 0,1 76,33\" stroke=\"" + symbol_color + "\" stroke-width=\"11\" stroke-linecap=\"round\"/><path d=\"M 124,33 A 92,92 0 0,1 192,124\" stroke=\"" + symbol_color + "\" stroke-width=\"11\" stroke-linecap=\"round\"/><circle cx=\"100\" cy=\"27\" r=\"15\" fill=\"" + symbol_color + "\"/></svg><span class=\"wm\">BAAYAN · বয়ান</span></div><span class=\"source\">" + src_safe + "</span></div>",
        "</body>",
        "</html>",
    ]
    return "\n".join(lines)


def main() -> None:
    os.makedirs(CARDS_DIR, exist_ok=True)
    drafts = []
    if os.path.exists(DRAFTS_PATH):
        with open(DRAFTS_PATH, "r", encoding="utf-8") as f:
            drafts = json.load(f).get("drafts", [])

    if not drafts:
        drafts = [
            {
                "category": "Tech/AI",
                "source": "BAAYAN টেমপ্লেট যাচাই",
                "title_en": "বয়ান নিউজ কার্ড টেমপ্লেট পরীক্ষামূলক সংস্করণ",
                "article_bn": (
                    "১. শিরোনাম: বয়ান নিউজ কার্ড টেমপ্লেট পরীক্ষামূলক সংস্করণ\n"
                    "- স্বয়ংক্রিয়ভাবে ১০৮০x১০৮০ পিক্সেলের বাংলা নিউজ কার্ড তৈরি হচ্ছে।"
                ),
            }
        ]

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1080})

        for idx, draft in enumerate(drafts[:6], start=1):
            article = draft.get("article_bn", "")
            headline = extract_field(article, "১. শিরোনাম", draft.get("title_en", "বয়ান আপডেট"))
            summary_match = re.search(r"-\s*(.+)", article)
            summary_line = summary_match.group(1).strip() if summary_match else ""
            html_content = build_card_html(
                category=draft.get("category", "Tech/AI"),
                headline=headline,
                summary_line=summary_line,
                source=draft.get("source", ""),
                status_label="নিশ্চিত",
                dark=(idx % 2 == 0),
            )
            page.set_content(html_content, wait_until="networkidle")
            out_file = os.path.join(CARDS_DIR, f"card_{idx}.png")
            page.screenshot(path=out_file, full_page=False)
            print(f"Rendered {out_file}")

        browser.close()


if __name__ == "__main__":
    main()
