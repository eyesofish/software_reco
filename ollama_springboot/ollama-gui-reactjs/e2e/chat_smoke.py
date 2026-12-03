"""Build the chat UI and exercise it in an isolated Chromium browser."""

import os
import shutil
import subprocess
import sys
import traceback
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit

try:
    from playwright.sync_api import Error, sync_playwright
except ModuleNotFoundError as error:
    if error.name != "playwright":
        raise
    raise SystemExit("Install the browser test dependency with: python -m pip install playwright") from error

from chat_scenario import run_scenario
from ui_layout import check_layout


GUI = Path(__file__).resolve().parents[1]
OUTPUT = GUI / ".runtime" / "ui-smoke"


class ChatFiles(SimpleHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/login" or path == "/ollama-gui-reactjs" or path.startswith("/ollama-gui-reactjs/"):
            self.path = "/index.html"
        super().do_GET()

    def log_request(self, code="-", size="-"):
        if isinstance(code, int) and code >= 400:
            super().log_request(code, size)


def build_app(directory, origin):
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if npm is None:
        raise SystemExit("npm is required to build the chat UI.")
    env = {**os.environ, "BUILD_PATH": directory, "PUBLIC_URL": "/", "REACT_APP_CHAT_API_URL": f"{origin}/api/chat"}
    subprocess.run([npm, "run", "build"], cwd=GUI, env=env, check=True)


def run_viewport(browser, origin, width):
    last_check = "login"

    def layout(page, stage, controls, containers):
        nonlocal last_check
        last_check = stage
        check_layout(page, stage, controls, containers)

    def capture(page, filename):
        page.evaluate("document.fonts.ready.then(() => true)")
        page.screenshot(path=OUTPUT / filename, animations="disabled", caret="hide")
        print(f"  {OUTPUT / filename}", flush=True)

    context = browser.new_context(
        viewport={"width": width, "height": 900}, device_scale_factor=1, locale="en-US",
        color_scheme="light", reduced_motion="reduce", service_workers="block",
    )
    try:
        # The About page can use a remote font. Exercise the local fallback.
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
        page = context.new_page()
        page.set_default_timeout(10_000)
        print(f"Running chat smoke at {width}x900", flush=True)
        try:
            run_scenario(page, origin, width, capture, layout)
            (OUTPUT / f"failure-{width}x900.png").unlink(missing_ok=True)
            return True
        except Exception:
            print(f"FAILED at {width}x900, last layout check: {last_check}, URL: {page.url}", file=sys.stderr)
            traceback.print_exc()
            try:
                filename = f"failure-{width}x900.png"
                page.screenshot(path=OUTPUT / filename, animations="disabled", caret="hide")
                print(f"Failure screenshot: {OUTPUT / filename}", file=sys.stderr)
            except Error as error:
                print(f"Could not capture failure screenshot: {error}", file=sys.stderr)
            return False
    finally:
        context.close()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Error as error:
            raise SystemExit(f"{error}\nInstall the matching Chromium with: python -m playwright install chromium") from error
        try:
            with TemporaryDirectory(prefix="build-", dir=OUTPUT) as build:
                handler = partial(ChatFiles, directory=build)
                with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
                    origin = f"http://127.0.0.1:{server.server_port}"
                    build_app(build, origin)
                    worker = Thread(target=server.serve_forever, daemon=True)
                    worker.start()
                    try:
                        results = [run_viewport(browser, origin, width) for width in (1440, 768)]
                    finally:
                        server.shutdown()
                        worker.join()
        finally:
            browser.close()
    if all(results):
        print(f"Both chat smoke viewports passed. Screenshots: {OUTPUT}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
