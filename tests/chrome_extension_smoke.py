"""Run with Playwright Chromium installed: python tests/chrome_extension_smoke.py."""
import os
import json
import shutil
from urllib.parse import urlsplit
import struct
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright

JSON = b'{"asset":{"version":"2.0"}} '
GLB = struct.pack("<4sIII4s", b"glTF", 2, 20 + len(JSON), len(JSON), b"JSON") + JSON
ROOT = Path(__file__).resolve().parents[1] / "chrome-extension"


class Viewer(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            body = b'<title>GLB Smoke Test</title><button onclick="fetch(\'/asset\')">View in 3D</button>'
            mime = "text/html"
        elif self.path in ("/asset", "/Moon%20Tall.glb?v=1"):
            body, mime = GLB, "application/octet-stream"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


with ThreadingHTTPServer(("127.0.0.1", 0), Viewer) as server, tempfile.TemporaryDirectory() as temp:
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # A normal toolbar click grants activeTab. Headless has no toolbar, so
        # give this isolated test copy tabs access and load its popup as a page.
        test_extension = Path(temp) / "extension"
        shutil.copytree(ROOT, test_extension)
        manifest = test_extension / "manifest.json"
        config = json.loads(manifest.read_text(encoding="utf-8"))
        config["permissions"].append("tabs")
        site = os.environ.get("GLB_EXTENSION_TEST_SITE")
        config["host_permissions"] = ["http://127.0.0.1/*"]
        if site:
            origin = urlsplit(site)
            config["host_permissions"].append(f"{origin.scheme}://{origin.hostname}/*")
        manifest.write_text(json.dumps(config), encoding="utf-8")
        with sync_playwright() as pw:
            browser = pw.chromium.launch_persistent_context(
                str(Path(temp) / "profile"), channel=os.environ.get("GLB_TEST_CHANNEL", "chromium"), headless=True,
                args=[f"--disable-extensions-except={test_extension}", f"--load-extension={test_extension}"],
            )
            worker = browser.service_workers[0] if browser.service_workers else browser.wait_for_event("serviceworker", timeout=8000)
            viewer = browser.pages[0]
            url = site or f"http://127.0.0.1:{server.server_port}/"
            viewer.goto(url, wait_until="domcontentloaded")
            if site:
                viewer.wait_for_function(
                    "() => performance.getEntriesByType('resource').some(e => new URL(e.name).pathname.endsWith('/moon-tall.glb'))",
                    timeout=30000,
                )
            else:
                viewer.evaluate("async () => { await (await fetch('/Moon%20Tall.glb?v=1')).arrayBuffer(); }")
            loaded_at = viewer.evaluate("performance.timeOrigin")
            url = viewer.url
            tab_id = worker.evaluate("async url => (await chrome.tabs.query({})).find(t => t.url === url).id", url)
            popup = browser.new_page()
            popup.goto(worker.url.rsplit("/", 1)[0] + "/popup.html")
            found = popup.evaluate("tabId => chrome.runtime.sendMessage({action: 'findLoaded', tabId})", tab_id)
            assert found["ok"], found
            target = "moon-tall.glb" if site else "Moon Tall.glb"
            entry = next(entry for entry in found["items"] if entry["label"] == target)
            assert popup.evaluate(
                "data => chrome.runtime.sendMessage({action:'downloadLoaded', ...data})",
                {"tabId": tab_id, "index": entry["index"], "token": found["token"]},
            ) == {"ok": True}
            saved = worker.evaluate("""async id => {
                const key = 'status:' + id;
                for (let i = 0; i < 80; i++) {
                    const [item] = await chrome.downloads.search({state:'complete'});
                    if (item && (await chrome.storage.session.get(key))[key]?.state === 'complete') return item;
                    await new Promise(r => setTimeout(r, 100));
                }
                return null;
            }""", tab_id)
            assert saved, "Loaded download did not finish"
            contents = Path(saved["filename"]).read_bytes()
            assert struct.unpack_from("<4sII", contents) == (b"glTF", 2, len(contents))
            assert worker.evaluate("""async id => {
                const key = 'status:' + id;
                return (await chrome.storage.session.get(key))[key].name;
            }""", tab_id) == target
            assert viewer.evaluate("performance.timeOrigin") == loaded_at
            print(f"Found {len(found['items'])} loaded GLBs; saved {target} ({len(contents)} bytes), without navigation.")
            if site:
                browser.close()
                raise SystemExit(0)
            assert contents == GLB
            assert popup.evaluate("tabId => chrome.runtime.sendMessage({action: 'start', tabId})", tab_id)
            assert worker.evaluate("async id => (await chrome.storage.session.get('status:' + id))['status:' + id].state", tab_id) == "capturing"
            viewer.get_by_role("button", name="View in 3D").click()
            worker.evaluate("""async id => {
                for (let i = 0; i < 80; i++) {
                    const key = 'status:' + id;
                    if ((await chrome.storage.session.get(key))[key]?.state === 'complete') return;
                    await new Promise(r => setTimeout(r, 100));
                }
                const stored = await chrome.storage.session.get(null);
                throw new Error('Download did not complete: ' + JSON.stringify(stored));
            }""", tab_id)
            item = worker.evaluate("async () => (await chrome.downloads.search({state: 'complete'}))[0]")
            assert Path(item["filename"]).read_bytes() == GLB, item["filename"]
            assert not viewer.is_closed()
            assert worker.evaluate("id => chrome.action.getBadgeText({tabId: id})", tab_id) == ""
            assert worker.evaluate("""async tabId => {
                try {
                    await chrome.debugger.sendCommand({tabId}, 'Network.enable');
                    return false;
                } catch { return true; }
            }""", tab_id)
            print("Extension captured verified bytes, saved GLB, detached and kept tab open.")
            browser.close()
    finally:
        server.shutdown()
        thread.join()
