"""Run the built website in headless Chrome: upload, fit, plot and download.

Needs Google Chrome and Playwright:
uv run --no-project --with playwright python packaging/autogrowth/verify_web.py <site>
"""

import argparse
import csv
import functools
import io
import re
import threading
import time
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import expect, sync_playwright

EXAMPLES = Path(__file__).resolve().parents[2] / "AutoGrowth/data"
OD_DATA = EXAMPLES / "batch_example/example_batch_data_od_readings.csv"
START_TIMEOUT = 600_000  # ms; the first start downloads about 60 MB
PREFIX = "/growthcurves_app"  # GitHub Pages serves the site below the repo name


# Text and times of the spinners drawn on the page, in window.spinners.
RECORD_SPINNERS = """() => {
  window.spinners = [];
  window.spinnerObserver?.disconnect();
  window.spinnerObserver = new MutationObserver(() => {
    const element = document.querySelector('[data-testid="stSpinner"]');
    const last = window.spinners.at(-1);
    if (element && (!last || last.hidden))
      window.spinners.push({ text: element.innerText, shown: performance.now() });
    else if (!element && last && !last.hidden) last.hidden = performance.now();
  });
  window.spinnerObserver.observe(document.body, { childList: true, subtree: true });
}"""


class PagesHandler(SimpleHTTPRequestHandler):
    """Serve files like GitHub Pages: below a prefix, with a custom 404 page."""

    def translate_path(self, path):
        return super().translate_path(path.removeprefix(PREFIX))

    def send_error(self, code, message=None, explain=None):
        if code != 404:
            return super().send_error(code, message, explain)
        body = Path(self.directory, "404.html").read_bytes()
        self.send_response(404)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def check_app(page, url, screenshots):
    started = time.monotonic()

    def step(name):
        # A rerun may still have to start, so wait until the app stays idle.
        app = page.get_by_test_id("stApp")
        idle = 0
        while idle < 10:
            page.wait_for_timeout(100)
            state = app.get_attribute("data-test-script-state")
            idle = idle + 1 if state == "notRunning" else 0
        errors = page.locator('[data-testid="stException"]')
        assert errors.count() == 0, f"{name}: {errors.first.inner_text()}"
        if screenshots:
            page.screenshot(path=screenshots / f"{name}.png", full_page=True)
        print(f"{time.monotonic() - started:6.1f} s  {name}", flush=True)

    def click_and_see_spinner(button, text):
        # Spinners can be short, so record them in the page instead of polling.
        page.evaluate(RECORD_SPINNERS)
        page.get_by_role("button", name=button).click()
        page.wait_for_function(
            "text => window.spinners.some(s => s.text.includes(text) && s.hidden)",
            arg=text,
        )
        for spinner in page.evaluate("window.spinners"):
            seconds = (spinner["hidden"] - spinner["shown"]) / 1000
            print(f"{'':8}  spinner for {seconds:.1f} s: {spinner['text']}")

    def open_page(title):
        page.get_by_role("link", name=title, exact=True).first.click()
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()

    page.goto(url)
    heading = page.get_by_role("heading", name="Upload Data", exact=True)
    expect(heading).to_be_visible(timeout=START_TIMEOUT)
    expect(page.locator("#loading")).to_have_count(0)
    step("start")

    upload = page.get_by_test_id("stFileUploader").filter(
        has_text="PioReactor OD table"
    )
    upload.locator("input[type=file]").set_input_files(OD_DATA)
    expect(upload).to_contain_text("1.4MB")  # the name is shortened
    step("upload")

    # ECOD needs pyod, which only works with the numba stand-in.
    method = page.get_by_test_id("stSelectbox").filter(has_text="Outlier detection")
    option = page.get_by_role("option", name="ECOD", exact=True)
    for _ in range(5):  # a rerun of the app can close the list again
        method.get_by_role("combobox").click()
        try:
            option.click(timeout=3_000)
            break
        except PlaywrightTimeout:
            page.keyboard.press("Escape")
    expect(page.get_by_text("ECOD factor for outlier removal")).to_be_visible()
    step("select-ecod")
    # ECOD does not accept missing values.
    page.get_by_text(re.compile("^Impute missing")).click()
    step("impute")
    click_and_see_spinner("Apply options to uploaded data", "Applying ECOD")
    expect(
        page.get_by_role("heading", name="Processing summary of OD readings")
    ).to_be_visible()
    expect(page.locator(".js-plotly-plot").first).to_be_visible()
    step("process")

    open_page("Growth Analysis")
    click_and_see_spinner("Run Analysis", "Fitting curves")
    expect(
        page.get_by_role("heading", name="Step 3. Summary and Downloads")
    ).to_be_visible()
    expect(page.locator(".js-plotly-plot").first).to_be_visible()
    step("analysis")

    open_page("Comparative Plots")
    page.get_by_role("button", name="Generate comparative plots").click()
    expect(
        page.get_by_role("heading", name="Step 3. Comparative Plots")
    ).to_be_visible()
    expect(page.locator(".js-plotly-plot").first).to_be_visible()
    step("comparative-plots")

    open_page("Downloads")
    click_and_see_spinner("Store QurvE format data", "Converting to QurvE")
    with page.expect_download() as download:
        page.get_by_role("button", name="Download QurvE format data").click()
    assert zipfile.is_zipfile(download.value.path()), "QurvE file is not an xlsx"
    click_and_see_spinner("Prepare session state download", "Building session")
    with page.expect_download() as download:
        page.get_by_role("button", name="Download session state ZIP").click()
    session = Path(download.value.path()).read_bytes()
    assert zipfile.ZipFile(io.BytesIO(session)).namelist()
    step("downloads")

    # Last, as a failed download can replace the app by an error page of the browser.
    tables = page.locator(".st-key-card_downloads_tables")
    buttons = tables.get_by_test_id("stDownloadButton").get_by_role("button")
    expect(buttons).to_have_count(4)  # one per data processing step
    for number in range(4):
        button = buttons.nth(number)
        label = button.get_by_test_id("stMarkdownContainer").inner_text()
        name = " ".join(label.split())
        try:
            with page.expect_download(timeout=10_000) as download:
                button.click()
            path = download.value.path()
        except PlaywrightTimeout as error:
            raise AssertionError(f"No file from button: {name}") from error
        with open(path, encoding="utf-8", newline="") as file:
            header, *rows = csv.reader(file)
        assert len(header) > 1 and rows, f"No data table from button: {name}"
    step("download-tables")

    # Reloading a page of the app restarts it, instead of showing "not found".
    assert page.url != url
    page.reload()
    page.wait_for_url(url)
    expect(heading).to_be_visible(timeout=START_TIMEOUT)
    step("reload")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument(
        "--profile", type=Path, help="browser profile folder, to reuse downloads"
    )
    parser.add_argument("--verbose", action="store_true", help="show browser logs")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)

    handler = functools.partial(PagesHandler, directory=str(args.site.resolve()))
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    expect.set_options(timeout=30_000)
    with sync_playwright() as playwright:
        # An empty profile path is a temporary profile.
        browser = playwright.chromium.launch_persistent_context(
            args.profile or "",
            channel="chrome",
            viewport={"width": 1600, "height": 1000},
        )
        page = browser.new_page()
        page.set_default_timeout(30_000)
        logs = []

        def log(message):
            if "DEBUG" not in message.text:
                logs.append(message.text)
                if args.verbose:
                    print("   ", message.text[:300], flush=True)

        page.on("console", log)
        try:
            check_app(
                page,
                f"http://127.0.0.1:{server.server_port}{PREFIX}/autogrowth/",
                args.screenshots,
            )
        except BaseException:
            print("\n".join(logs[-60:]))
            if args.screenshots:
                page.screenshot(path=args.screenshots / "failure.png", full_page=True)
            raise
        finally:
            browser.close()
    print("AutoGrowth works in the browser")


if __name__ == "__main__":
    main()
