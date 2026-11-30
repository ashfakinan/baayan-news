"""Renders 1080x1080 news cards (BAAYAN design) as JPEG for Facebook/Instagram."""
import html
import os

from playwright.sync_api import sync_playwright

from common import CARDS_DIR, CATEGORY_LABELS, DRAFTS_PATH, load_json

TEMPLATE = """<!DOCTYPE html>
<html lang="bn"><head><meta charset="UTF-8"><style>
@import url('https://fonts.googleapis.com/css2?family=Syne:wght@800&family=Noto+Sans+Bengali:wght@400;500;600;700;800&display=swap');
*{box-sizing:border-box;margin:0;padding:0}
body{width:1080px;height:1080px;background:%BG%;font-family:'Noto Sans Bengali',sans-serif;position:relative;overflow:hidden;padding:76px 82px;display:flex;flex-direction:column;justify-content:space-between}
.echo{position:absolute;%ECHO_POS%width:780px;opacity:%ECHO_OP%;pointer-events:none}
.top{display:flex;justify-content:space-between;align-items:center;position:relative;z-index:2}
.tags{display:flex;align-items:center;gap:14px}
.dot{width:14px;height:14px;border-radius:50%;background:#E8900A}
.cat{font-family:'Syne','Noto Sans Bengali',sans-serif;font-size:22px;font-weight:800;letter-spacing:0.08em;color:#E8900A;margin-left:-2px}
.pill{font-size:18px;font-weight:700;color:%PILL_C%;background:%PILL_BG%;padding:6px 16px;border-radius:999px}
.middle{position:relative;z-index:2;display:flex;flex-direction:column;gap:34px;margin:auto 0}
.headline{font-size:58px;font-weight:800;line-height:1.28;color:%HL%;max-width:916px}
.explainer{font-size:38px;font-weight:500;line-height:1.5;color:%FACT%;max-width:900px}
.nudge{font-size:22px;font-weight:700;color:#E8900A}
.facts{display:flex;flex-direction:column;gap:22px;max-width:900px}
.fact{display:flex;gap:18px;font-size:34px;font-weight:500;line-height:1.5;color:%FACT%}
.fact:before{content:'';flex:none;width:12px;height:12px;border-radius:50%;background:#E8900A;margin-top:18px}
.bottom{position:relative;z-index:2;padding-top:28px;border-top:2px solid %BORDER%;display:flex;justify-content:space-between;align-items:center}
.brand{display:flex;align-items:center;gap:14px}
.wm{font-family:'Syne','Noto Sans Bengali',sans-serif;font-size:24px;font-weight:800;letter-spacing:5px;color:%WM%}
.source{font-size:20px;font-weight:500;color:%META%}
</style></head><body>
%ECHO_SVG%
<div class="top"><div class="tags"><div class="dot"></div><div class="cat">%CAT%</div><div class="pill">%STATUS%</div></div>%LOGO48%</div>
<div class="middle"><div class="headline">%HEADLINE%</div>%BODY%</div>
<div class="bottom"><div class="brand">%LOGO34%<span class="wm">BAAYAN · বয়ান</span></div><span class="source">%SOURCE%</span></div>
</body></html>"""


def logo(width: int, color: str, stroke: float, dot: float) -> str:
    return (
        f'<svg width="{width}" viewBox="0 0 200 136" fill="none">'
        f'<path d="M 8,124 A 92,92 0 0,1 76,33" stroke="{color}" stroke-width="{stroke}" stroke-linecap="round"/>'
        f'<path d="M 124,33 A 92,92 0 0,1 192,124" stroke="{color}" stroke-width="{stroke}" stroke-linecap="round"/>'
        f'<circle cx="100" cy="27" r="{dot}" fill="{color}"/></svg>'
    )


def build_card_html(category, headline, explainer, bullets, source, status_label="নিশ্চিত", dark=False) -> str:
    sym = "#FFFFFF" if dark else "#2B5FAA"
    if bullets:
        facts = "".join(
            f'<div class="fact">{html.escape(x if len(x) <= 120 else x[:117] + "…")}</div>'
            for x in bullets[:3]
        )
        body = f'<div class="facts">{facts}</div><div class="nudge">বিস্তারিত ক্যাপশনে</div>'
    else:  # old drafts with only an explainer
        body = (
            f'<div class="explainer">{html.escape(explainer)}</div>'
            f'<div class="nudge">বিস্তারিত ক্যাপশনে</div>'
        )
    echo = logo(780, sym, 7.5, 13.5).replace('width="780"', 'class="echo"')
    values = {
        "%BG%": "#1C2440" if dark else "#F8F6F2",
        "%HL%": "#FFFFFF" if dark else "#1C2440",
        "%FACT%": "rgba(255,255,255,0.88)" if dark else "#374151",
        "%WM%": "#FFFFFF" if dark else "#1C2440",
        "%META%": "rgba(255,255,255,0.45)" if dark else "#9CA3AF",
        "%BORDER%": "rgba(255,255,255,0.12)" if dark else "#E5E1D8",
        "%PILL_C%": "#FFFFFF" if dark else "#2B5FAA",
        "%PILL_BG%": "rgba(255,255,255,0.18)" if dark else "rgba(43,95,170,0.12)",
        "%ECHO_OP%": "0.055" if dark else "0.07",
        "%ECHO_POS%": "left:-160px;top:-100px;" if dark else "right:-160px;bottom:-100px;",
        "%ECHO_SVG%": echo,
        "%LOGO48%": logo(48, sym, 10, 14),
        "%LOGO34%": logo(34, sym, 11, 15),
        "%CAT%": html.escape(category or "NEWS"),
        "%STATUS%": html.escape(status_label),
        "%HEADLINE%": html.escape(headline or "বয়ান আপডেট"),
        "%BODY%": body,
        "%SOURCE%": html.escape(f"সূত্র: {source}" if source else "BAAYAN · বয়ান"),
    }
    out = TEMPLATE
    for key, val in values.items():
        out = out.replace(key, val)
    return out


def main() -> None:
    os.makedirs(CARDS_DIR, exist_ok=True)
    drafts = load_json(DRAFTS_PATH, {}).get("drafts", [])
    keep = {f"{d['id']}.jpg" for d in drafts}

    # remove cards of drafts that rolled off the list (keeps repo small)
    for f in os.listdir(CARDS_DIR):
        if f.endswith((".jpg", ".png")) and f not in keep:
            os.remove(os.path.join(CARDS_DIR, f))

    todo = [d for d in drafts if not os.path.exists(os.path.join(CARDS_DIR, f"{d['id']}.jpg"))]
    if not todo:
        print("No new cards to render.")
        return

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1080})
        for d in todo:
            page_html = build_card_html(
                category=CATEGORY_LABELS.get(d["category"], d["category"].upper()),
                headline=d["headline"],
                explainer=d.get("explainer", ""),
                bullets=d.get("bullets", []),
                source=d.get("source", ""),
                status_label=d.get("status", "নিশ্চিত"),
                dark=(int(d["id"], 16) % 2 == 0),
            )
            page.set_content(page_html, wait_until="networkidle")
            page.wait_for_timeout(500)
            out = os.path.join(CARDS_DIR, f"{d['id']}.jpg")
            page.screenshot(path=out, type="jpeg", quality=92)
            print(f"Rendered {out}")
        browser.close()


if __name__ == "__main__":
    main()
