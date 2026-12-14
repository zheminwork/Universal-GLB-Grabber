"""Capture GLBs received by a fresh, ordinary Chromium browser session."""
from __future__ import annotations

import time
from collections import deque
from contextlib import contextmanager
from urllib.parse import urlsplit

MAX_BYTES = 128 * 1024 * 1024
MAX_PROBES = 120
MAX_ASSETS = 16
QUIET_SECONDS = 2.0
BINARY_MIME = {"", "application/octet-stream", "binary/octet-stream", "application/binary"}
GLB_MIME = {"model/gltf-binary", "application/gltf-binary"}
VIEW_BUTTON = r"^(view in 3d|show in 3d|3d view|3d 查看|3d 预览|查看 3d|以 3d 查看)$"


def public_label(url: str) -> str:
    parts = urlsplit(url)
    return parts._replace(query="", fragment="").geturl()


def should_probe(url, resource_type, headers):
    if urlsplit(url).scheme not in {"http", "https"}:
        return False
    mime = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    size = headers.get("content-length", "")
    if size.isdigit() and not 20 <= int(size) <= MAX_BYTES:
        return False
    return (
        urlsplit(url).path.lower().endswith(".glb")
        or mime in GLB_MIME
        or (resource_type in {"fetch", "xhr", "other"} and mime in BINARY_MIME)
    )


@contextmanager
def capture_glbs(url, seconds, nav_timeout, auto_3d, log, validate, *, headless=False, full_window=False):
    """Yield verified responses, retaining ownership of the browser until export ends."""
    import re
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "浏览器模式需要 Playwright：python -m pip install -r requirements.txt / "
            "Browser mode requires Playwright: python -m pip install -r requirements.txt"
        ) from exc

    assets = {}
    pending = deque(maxlen=MAX_PROBES)
    probes = retained = 0
    title = ""
    with sync_playwright() as pw:
        for channel in ("msedge", "chrome", None):
            try:
                browser = pw.chromium.launch(channel=channel, headless=headless)
                break
            except Error:
                continue
        else:
            raise RuntimeError(
                "无法启动浏览器。请安装 Edge、Chrome 或运行 python -m playwright install chromium / "
                "Could not launch a browser. Install Edge or Chrome, or run python -m playwright install chromium."
            )

        try:
            context = browser.new_context()
            context.on("requestfinished", lambda request: pending.append(request))
            page = context.new_page()
            log(
                "请在新浏览器窗口点击 3D 预览 / Click the 3D preview in the new browser window."
            )
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=nav_timeout * 1000)
            except Error as exc:
                if browser.is_connected() and not page.is_closed():
                    log(f"页面未完成加载，可继续尝试 / Page did not finish loading; you can still try: {type(exc).__name__}")
            deadline = time.monotonic() + seconds
            clicked = False
            last_capture = None
            while browser.is_connected() and time.monotonic() < deadline:
                if not context.pages and not pending:
                    break
                while pending and probes < MAX_PROBES and time.monotonic() < deadline:
                    request = pending.popleft()
                    try:
                        if request.url in assets:
                            continue
                        response = request.response()
                        if not response or response.status != 200 or not should_probe(
                            response.url, request.resource_type, response.headers
                        ):
                            continue
                        probes += 1
                        data = response.body()
                        if retained + len(data) > MAX_BYTES:
                            continue
                        validate(data)
                    except (Error, ValueError):
                        continue
                    assets[response.url] = data
                    retained += len(data)
                    last_capture = time.monotonic()
                    log(f"已捕获 GLB / GLB captured: {public_label(response.url)} ({len(data):,} bytes)")
                    if len(assets) >= MAX_ASSETS or retained >= MAX_BYTES:
                        break
                if probes >= MAX_PROBES or len(assets) >= MAX_ASSETS or retained >= MAX_BYTES:
                    log("已达到捕获上限 / Capture limit reached.")
                    break
                if not full_window and last_capture is not None and time.monotonic() - last_capture >= QUIET_SECONDS:
                    break
                if not page.is_closed():
                    try:
                        title = title or page.title()
                        if auto_3d and not clicked:
                            button = page.get_by_role("button", name=re.compile(VIEW_BUTTON, re.I)).first
                            if button.is_visible():
                                button.click(timeout=500)
                                clicked = True
                    except Error:
                        pass
                # A Playwright call pumps network events; Python sleep alone does not.
                if not context.pages:
                    break
                try:
                    context.pages[0].wait_for_timeout(200)
                except (Error, IndexError):
                    continue
            yield title, [(public_label(url), data) for url, data in assets.items()]
        finally:
            if browser.is_connected():
                try:
                    browser.close()
                except Error as exc:
                    log(f"无法确认浏览器已关闭 / Could not confirm browser closure: {type(exc).__name__}")
