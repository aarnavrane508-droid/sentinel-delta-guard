"""Drive the full journey in headless Chromium and capture screenshots (desktop + mobile, both themes).
Usage: python tests/e2e_journey.py [base_url]   (server must be running)"""
import sys
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
OUT = Path(__file__).resolve().parent.parent / "artifacts" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)
report = {"console_errors": [], "steps": []}

def journey(page, tag):
    page.goto(BASE + "/#/guard", wait_until="networkidle")
    page.wait_for_selector(".verdict", timeout=60000)
    first = page.inner_text(".vbadge")
    report["steps"].append({tag: "initial verdict " + first.strip()})
    # change inputs -> new result
    page.fill("#size", "400"); page.fill("#leverage", "100")
    page.wait_for_timeout(1500)
    report["steps"].append({tag: "after size/lev change " + page.inner_text(".vbadge").strip() + " | " + page.inner_text(".sizes").replace("\n", " ")[:80]})
    # scenarios
    for chip in page.query_selector_all("#scenarioChips .chip")[1:]:
        label = chip.inner_text().split("\n")[0]
        chip.click(); page.wait_for_timeout(1500)
        report["steps"].append({tag: f"scenario {label}: " + page.inner_text(".vbadge").strip()})
    page.click("#scenarioChips .chip[data-scn=live]"); page.wait_for_timeout(1200)
    # vol slider
    page.fill("#size", "2"); page.fill("#leverage", "5"); page.fill("#equity", "5000")
    page.eval_on_selector("#volSlider", "e => { e.value = 2.5; e.dispatchEvent(new Event('input')); }")
    page.wait_for_timeout(1500)
    report["steps"].append({tag: "vol 2.5x: " + page.inner_text(".vbadge").strip()})
    # trust ladder observe
    page.click("#modeSeg button[data-mode=observe]"); page.wait_for_timeout(1500)
    report["steps"].append({tag: "observe: " + page.inner_text(".vbadge").strip()})
    page.click("#modeSeg button[data-mode=full]"); page.wait_for_timeout(800)
    # language
    page.click("button[data-lang=hinglish]"); page.wait_for_timeout(300)
    report["steps"].append({tag: "hinglish receipt: " + page.inner_text("#receiptText")[:90]})
    page.click("button[data-lang=en]")
    page.click(".qchips .chip >> nth=1"); page.wait_for_timeout(1500)
    report["steps"].append({tag: "ask: " + page.inner_text("#askOut")[:120]})
    # chaos
    page.click("#chaosBtn"); page.wait_for_timeout(2500)
    report["steps"].append({tag: "chaos: " + page.inner_text(".vbadge").strip()})
    # protect
    page.goto(BASE + "/#/protect"); page.wait_for_timeout(500)
    page.click("#protectBtn"); page.wait_for_selector("#protectBox .verdict", timeout=30000)
    report["steps"].append({tag: "protect: " + page.inner_text("#protectBox .vbadge").strip()})
    # value tabs
    page.goto(BASE + "/#/value"); page.wait_for_selector("#valueKpis .kpi", timeout=60000)
    page.click("#tab-replay"); page.wait_for_selector("#savedBox .kpi", timeout=60000)
    report["steps"].append({tag: "saved you: " + page.inner_text("#savedBox .kpi >> nth=0").replace("\n", " ")})
    page.click("#tab-radar"); page.wait_for_selector("#radarBox .kpi", timeout=90000)
    report["steps"].append({tag: "radar: " + page.inner_text("#radarBox .stack").replace("\n", " ")})
    page.click("#tab-cohort")
    # contract + beta views
    page.goto(BASE + "/#/contract"); page.wait_for_selector(".label-card", timeout=60000)
    report["steps"].append({tag: "contract grade: " + page.inner_text(".grade")})
    page.goto(BASE + "/#/beta"); page.wait_for_selector("#scanTable tbody tr td b", timeout=60000)
    report["steps"].append({tag: "beta scanner: " + page.inner_text("#scanSum").replace("\n", " ")})
    page.goto(BASE + "/#/markets"); page.wait_for_function("document.querySelector('#liveDot').classList.contains('on')", timeout=20000)
    report["steps"].append({tag: "markets live stream on"})

with sync_playwright() as p:
    b = p.chromium.launch()
    for theme in ("light", "dark"):
        for name, vp in (("desktop", {"width": 1440, "height": 900}), ("mobile", {"width": 390, "height": 844})):
            ctx = b.new_context(viewport=vp, color_scheme=theme, device_scale_factor=1)
            page = ctx.new_page()
            page.on("console", lambda m: m.type == "error" and report["console_errors"].append(m.text))
            page.on("pageerror", lambda e: report["console_errors"].append(str(e)))
            tag = f"{name}-{theme}"
            if name == "desktop" and theme == "light":
                journey(page, tag)
            else:
                page.goto(BASE, wait_until="networkidle")
                page.wait_for_selector(".m-tile", timeout=60000)          # landing: live mosaic
                page.wait_for_timeout(2500); page.screenshot(path=str(OUT / f"{tag}-landing.png"))
                page.click("#getStarted"); page.wait_for_selector(".ticker-item", timeout=60000)
            page.wait_for_timeout(800)
            page.screenshot(path=str(OUT / f"{tag}-full.png"), full_page=True)
            page.evaluate("window.scrollTo(0,0)"); page.screenshot(path=str(OUT / f"{tag}-top.png"))
            page.goto(BASE + "/#/guard"); page.wait_for_selector(".verdict", timeout=60000); page.wait_for_timeout(800)
            page.locator("#s3").screenshot(path=str(OUT / f"{tag}-decision.png"))
            ctx.close()
    b.close()
print(json.dumps(report, indent=1, ensure_ascii=False))
