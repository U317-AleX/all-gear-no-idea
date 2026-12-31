"""Run against a disposable local server using Playwright and Chrome."""

import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

from PIL import Image
from playwright.sync_api import expect, sync_playwright

PORT = int(os.getenv("TEST_PORT", "18765"))
URL = f"http://127.0.0.1:{PORT}"
OUT = Path("out/screenshots")


@contextmanager
def server():
    proc = subprocess.Popen([sys.executable, "-m", "pencilcase_audit", "--no-browser", "--port", str(PORT)])
    try:
        for _ in range(50):
            if proc.poll() is not None:
                raise RuntimeError("Server failed to start")
            try:
                with urlopen(URL + "/api/health", timeout=1) as response:
                    assert json.load(response)["status"] == "ok"
                break
            except OSError:
                time.sleep(.1)
        else:
            raise TimeoutError(URL)
        yield
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def check(page):
    def tab(name):
        page.click(f'[data-tab="{name}"]')

    def shot(name):
        expect(page.locator(".toast")).to_have_count(0)
        page.wait_for_timeout(550)
        assert page.evaluate("document.body.scrollWidth <= innerWidth"), name
        page.screenshot(path=OUT / (name + ".png"), animations="disabled")

    page.set_default_timeout(5000)
    page.on("dialog", lambda d: d.accept())
    with server():
        page.goto(URL)
        expect(page.locator("#overview-onboarding")).to_be_visible()
        shot("00-welcome")
        page.click('[data-jump="intake"]:visible')
        page.fill("#quick-name", "手填工具")
        page.fill("#quick-price", "99")
        page.fill("#quick-uses", "0")
        page.click("#intake-form [type=submit]")
        expect(page.locator("#intake-cost")).to_have_text("¥99.00")
        page.fill("#activity-commits", "6")
        page.fill("#activity-days", "4")
        page.click("#activity-form [type=submit]")
        expect(page.locator("#activity-summary")).to_contain_text("6 次提交")
        tab("ledger")
        page.click(".btn-edit-tool")
        page.fill("#tf-amount", "129")
        page.fill("#tf-notes", "NEVER_POST_NOTE")
        page.click("#form-tool [type=submit]")
        expect(page.locator("#ls-monthly")).to_have_text("¥129.00")
        tab("simulator")
        page.click("#btn-sim-apply-recs")
        expect(page.locator("#sim-annual-save")).to_have_text("¥1,548.00")
        tab("report")
        page.click("#btn-save-snapshot")
        expect(page.locator("#rep-history-table")).to_contain_text("129.00")

    with server():
        page.reload()
        expect(page.locator("#ov-monthly")).to_have_text("¥129.00")
        tab("ledger")
        with page.expect_download() as event:
            page.click("#btn-export-json")
        backup = OUT / "test.json"
        event.value.save_as(backup)
        assert "NEVER_POST_NOTE" in backup.read_text("utf-8")
        page.click(".btn-del-tool")
        expect(page.locator("#ledger-empty")).to_be_visible()
        page.set_input_files("#input-import-json", backup)
        expect(page.locator("#ls-monthly")).to_have_text("¥129.00")
        page.click("#btn-open-presets")
        page.check('[value="chatgpt-plus"]')
        page.check('[value="claude-pro"]')
        page.click("#btn-confirm-presets")
        expect(page.locator("#ledger-tbody tr")).to_have_count(3)
        expect(page.locator("#rep-overlap-badge")).to_contain_text("1 组重叠")
        page.fill("#ledger-search", "Claude")
        expect(page.locator("#ledger-tbody tr")).to_have_count(1)
        page.click(".btn-del-tool")
        page.fill("#ledger-search", "ChatGPT")
        page.click(".btn-del-tool")
        page.fill("#ledger-search", "")
        expect(page.locator("#ls-monthly")).to_have_text("¥129.00")
        page.click("#btn-toggle-demo")
        expect(page.locator("#demo-banner")).to_be_visible()
        tab("overview")
        shot("01-overview")
        tab("intake")
        shot("02-intake")
        tab("ledger")
        shot("03-ledger")
        tab("simulator")
        page.click("#btn-sim-apply-recs")
        expect(page.locator("#sim-annual-save")).to_have_text(page.locator("#ov-saveable").text_content())
        shot("04-simulator")
        tab("report")
        shot("05-report")
        for variant in ("receipt", "full"):
            page.check(f'input[value="{variant}"]')
            with page.expect_download() as event:
                page.click('[data-export-fmt="png"]')
            file = OUT / ("sample-" + variant + ".png")
            event.value.save_as(file)
            with Image.open(file) as image:
                image.verify()
        page.set_viewport_size({"width": 390, "height": 844})
        for name in ("overview", "intake", "ledger", "simulator", "report"):
            tab(name)
            shot("mobile-" + name)
        page.click("#btn-exit-demo")
        expect(page.locator("#demo-banner")).to_be_hidden()
        tab("ledger")
        expect(page.locator("#ls-monthly")).to_have_text("¥129.00")
        tab("intake")
        page.click("#quick-picks button", strict=False)
        page.select_option("#quick-cycle", "free")
        page.fill("#quick-uses", "15")
        page.click("#intake-form [type=submit]")
        expect(page.locator("#intake-count")).to_contain_text("2 / 200")
        tab("ledger")
        page.click(".btn-edit-tool", strict=False)
        page.select_option("#tf-cycle", "monthly")
        expect(page.locator("#tf-amount")).to_have_value("")
        page.click("#form-tool [type=submit]")
        expect(page.locator("#ledger-tbody")).to_contain_text("金额未填")
        page.click("#btn-clear-ledger")
        page.check("#clear-confirm-check")
        page.click("#btn-confirm-clear")
        expect(page.locator("#ledger-empty")).to_be_visible()


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        print("Chrome", browser.version)
        page = browser.new_page(viewport={"width": 1440, "height": 990})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("response", lambda r: errors.append(r.url) if r.status >= 400 else None)
        page.on("request", lambda r: errors.append(r.url) if "NEVER_POST_NOTE" in (r.post_data or "") else None)
        try:
            check(page)
        finally:
            if errors:
                print(errors)
            browser.close()
        assert not errors, errors
        print("Web checks passed")
