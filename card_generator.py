"""Renders 1080x1350 BAAYAN news cards (brand kit v1.0: indigo + signal yellow) as JPEG.
Text auto-shrinks to fit, so nothing overflows."""
import html
import os

from playwright.sync_api import sync_playwright

from common import CARDS_DIR, DRAFTS_PATH, load_json

W, H = 1080, 1350
CATS = {  # label, colour (from brand kit)
    "Tech": ("টেক", "#22D3EE"), "AI": ("এআই", "#A78BFA"), "Business": ("বিজনেস", "#FB923C"),
    "Sports": ("স্পোর্টস", "#34D399"), "Jobs": ("চাকরি", "#F472B6"),
}
STATUS_COLORS = {"নিশ্চিত": "#34D399", "আপডেট চলছে": "#FBBF24", "অনিশ্চিত": "#F43F5E"}

ICON = ('<rect width="100" height="100" rx="26" fill="#FFD23F"/>'
        '<path d="M26 28H74a8 8 0 0 1 8 8V58a8 8 0 0 1-8 8H52L36 80V66H26a8 8 0 0 1-8-8V36a8 8 0 0 1 8-8Z" fill="#1B1464"/>'
        '<circle cx="50" cy="47" r="8" fill="#FFD23F"/>')
LOGO_ICON = f'<svg viewBox="0 0 100 100" width="84" height="84">{ICON}</svg>'
LOGO_FULL = (f'<svg viewBox="0 0 272 100" height="74" role="img" aria-label="BAAYAN">{ICON}'
             '<text x="120" y="73" font-family="Anek Bangla,Hind Siliguri,sans-serif" font-weight="800" '
             'font-size="70" fill="#FFFFFF">বয়ান</text></svg>')

TEMPLATE = """<!DOCTYPE html>
<html lang="bn"><head><meta charset="UTF-8"><style>
@import url('https://fonts.googleapis.com/css2?family=Anek+Bangla:wght@800&family=Hind+Siliguri:wght@400;500;600&display=swap');
*{box-sizing:border-box;margin:0;padding:0}
body{width:1080px;height:1350px;background:#1B1464;color:#fff;font-family:'Hind Siliguri',sans-serif;position:relative;overflow:hidden;padding:84px 80px 72px;display:flex;flex-direction:column}
.glow{position:absolute;right:-230px;top:-230px;width:700px;height:700px;border-radius:50%;background:%C%;opacity:.18}
.glow2{position:absolute;left:-200px;bottom:120px;width:420px;height:420px;border-radius:50%;background:#FFD23F;opacity:.07}
.top{display:flex;justify-content:space-between;align-items:center;position:relative;z-index:2;flex:none}
.tag{background:%C%;color:#0E0B2B;font-weight:600;font-size:36px;padding:6px 34px 8px;border-radius:99px}
.mid{flex:1;min-height:0;display:flex;flex-direction:column;justify-content:center;gap:40px;position:relative;z-index:2;padding:30px 0}
.bar{width:96px;height:10px;border-radius:5px;background:#FFD23F;flex:none}
#hl{font-family:'Anek Bangla','Hind Siliguri',sans-serif;font-weight:800;font-size:84px;line-height:1.22}
#bd{font-weight:500;font-size:44px;line-height:1.5;color:#E3E0FF}
.bot{flex:none;position:relative;z-index:2;border-top:2px solid rgba(207,203,255,.22);padding-top:30px;display:flex;justify-content:space-between;align-items:center}
.meta{display:flex;flex-direction:column;gap:8px;font-size:32px;font-weight:500;color:#CFCBFF}
.st{display:inline-flex;align-items:center;gap:14px;color:#fff;font-weight:600}
.st:before{content:"";width:20px;height:20px;border-radius:50%;background:%S%}
</style></head><body>
<div class="glow"></div><div class="glow2"></div>
<div class="top">%ICON%<div class="tag">%CAT%</div></div>
<div class="mid"><div class="bar"></div><div id="hl">%HL%</div><div id="bd">%BD%</div></div>
<div class="bot"><div class="meta"><span class="st">%STATUS%</span><span>সূত্র: %SRC%</span></div>%FULL%</div>
</body></html>"""

FIT_JS = """() => {
  const mid = document.querySelector('.mid'), hl = document.getElementById('hl'), bd = document.getElementById('bd');
  const over = () => mid.scrollHeight > mid.clientHeight + 1;
  let h = 84, b = 44;
  while (over() && h > 54) { h -= 2; hl.style.fontSize = h + 'px'; }
  while (over() && b > 32) { b -= 1; bd.style.fontSize = b + 'px'; }
  return !over();
}"""


def build_html(d: dict) -> str:
    label, color = CATS.get(d["category"], (d["category"], "#22D3EE"))
    body = d.get("card_text") or " ".join(d.get("bullets", [])[:2]) or d.get("explainer", "")
    status = d.get("status", "আপডেট চলছে")
    vals = {
        "%C%": color, "%S%": STATUS_COLORS.get(status, "#FBBF24"), "%CAT%": html.escape(label),
        "%HL%": html.escape(d["headline"]), "%BD%": html.escape(body), "%STATUS%": html.escape(status),
        "%SRC%": html.escape(d.get("source", "")), "%ICON%": LOGO_ICON, "%FULL%": LOGO_FULL,
    }
    out = TEMPLATE
    for k, v in vals.items():
        out = out.replace(k, v)
    return out


def main() -> None:
    os.makedirs(CARDS_DIR, exist_ok=True)
    drafts = load_json(DRAFTS_PATH, {}).get("drafts", [])
    keep = {f"{d['id']}.jpg" for d in drafts}
    for f in os.listdir(CARDS_DIR):
        if f.endswith((".jpg", ".png")) and f not in keep:
            os.remove(os.path.join(CARDS_DIR, f))
    todo = [d for d in drafts if not os.path.exists(os.path.join(CARDS_DIR, f"{d['id']}.jpg"))]
    if not todo:
        print("No new cards to render.")
        return
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        for d in todo:
            page.set_content(build_html(d), wait_until="networkidle")
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(400)
            fits = page.evaluate(FIT_JS)
            if not fits:
                print(f"[WARN] Text still too long at minimum size: {d['headline'][:40]}")
            out = os.path.join(CARDS_DIR, f"{d['id']}.jpg")
            page.screenshot(path=out, type="jpeg", quality=92)
            print(f"Rendered {out}")
        browser.close()


if __name__ == "__main__":
    main()
