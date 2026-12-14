import json
import io
import os
import struct
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import browser_capture
import glb_compat
import universal_glb_grabber as grabber


PRODUCT = "https://www.ikea.com/gb/en/p/palycke-clip-on-hook-rack-80541155/"
PREVIEW = "https://web-api.ikea.com/gb/en/rotera/static/models/80541155-mini.glb"
DOC = b'{"asset":{"version":"2.0"}} '
GLB = struct.pack("<4sIII4s", b"glTF", 2, 20 + len(DOC), len(DOC), b"JSON") + DOC


class GrabberTests(unittest.TestCase):
    def test_compatibility_preserves_plain_glb_and_rejects_truncation(self):
        self.assertEqual(glb_compat.convert(GLB)[0], GLB)
        with self.assertRaises(ValueError):
            glb_compat.convert(GLB[:-1])

    def test_compatibility_decodes_draco_and_transcodes_webp(self):
        import DracoPy
        import numpy as np
        from PIL import Image

        draco = DracoPy.encode(
            np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32),
            np.array([[0, 1, 2]], dtype=np.int32), preserve_order=True,
        )
        position_id = DracoPy.decode(draco).attributes[0]["unique_id"]
        stream = io.BytesIO()
        Image.new("RGBA", (2, 2), (255, 0, 0, 128)).save(stream, "WEBP", lossless=True)
        webp = stream.getvalue()
        offset = (len(draco) + 3) & ~3
        binary = bytearray(draco.ljust(offset, b"\0") + webp)
        document = {
            "asset": {"version": "2.0"},
            "extensionsUsed": [glb_compat.DRACO, glb_compat.WEBP],
            "extensionsRequired": [glb_compat.DRACO, glb_compat.WEBP],
            "bufferViews": [
                {"buffer": 0, "byteLength": len(draco)},
                {"buffer": 0, "byteOffset": offset, "byteLength": len(webp)},
            ],
            "accessors": [
                {"componentType": 5123, "count": 3, "type": "SCALAR"},
                {"componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]},
            ],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 1}, "indices": 0, "extensions": {
                glb_compat.DRACO: {"bufferView": 0, "attributes": {"POSITION": position_id}}
            }}]}],
            "textures": [{"extensions": {glb_compat.WEBP: {"source": 0}}}],
            "images": [{"mimeType": "image/webp", "bufferView": 1}],
        }
        with tempfile.TemporaryDirectory() as temp:
            original = Path(temp) / "model.glb"
            grabber.write_glb_document(document, binary, original)
            before = original.read_bytes()
            self.assertEqual(grabber.main(["--convert", str(original)]), 0)
            self.assertEqual(original.read_bytes(), before)
            doc, payload = glb_compat.unpack_glb(original.with_stem("model - Blender").read_bytes())
            self.assertNotIn("extensionsRequired", doc)
            self.assertEqual(doc["textures"][0]["source"], 0)
            view = doc["bufferViews"][doc["images"][0]["bufferView"]]
            start = view["byteOffset"]
            with Image.open(io.BytesIO(payload[start:start + view["byteLength"]])) as image:
                self.assertEqual(image.format, "PNG")
                self.assertEqual(image.getpixel((0, 0)), (255, 0, 0, 128))
            index_view = doc["bufferViews"][doc["accessors"][0]["bufferView"]]
            self.assertEqual(struct.unpack_from("<3H", payload, index_view["byteOffset"]), (0, 1, 2))
            self.assertEqual(grabber.main(["--convert", str(original), "-o", str(original)]), 1)
            self.assertEqual(original.read_bytes(), before)

    def test_ikea_preview_url_is_restricted_to_product_urls(self):
        self.assertEqual(grabber.ikea_preview_url(PRODUCT + "?x=1"), PREVIEW)
        self.assertIsNone(grabber.ikea_preview_url(PRODUCT.replace("ikea.com", "ikea.com.example.org")))
        self.assertIsNone(grabber.ikea_preview_url("https://www.ikea.com/gb/en/"))

    def test_accepts_only_verified_preview_bytes(self):
        downloader = grabber.Downloader()
        with patch.object(downloader, "get", return_value=(b"<html>not a model</html>", PREVIEW, "text/html")):
            self.assertEqual(grabber.find_ikea_preview(downloader, PRODUCT), [])
        with patch.object(downloader, "get", return_value=(GLB, PREVIEW, "model/gltf-binary")):
            self.assertEqual(grabber.find_ikea_preview(downloader, PRODUCT)[0].data, GLB)

    def test_browser_export_does_not_refetch_response(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "model.glb"
            closed = []

            @contextmanager
            def capture(*_args, **_kwargs):
                yield "Test", [(PREVIEW, GLB)]
                self.assertEqual(out.read_bytes(), GLB)
                self.assertTrue(out.with_suffix(".json").exists())
                closed.append(True)

            with (
                patch.object(browser_capture, "capture_glbs", side_effect=capture),
                patch.object(grabber.Downloader, "get", side_effect=AssertionError("unexpected network request")),
            ):
                self.assertEqual(grabber.main([PRODUCT, "--browser", "-o", str(out)]), 0)
            self.assertEqual(closed, [True])
            self.assertEqual(out.read_bytes(), GLB)
            self.assertEqual(json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["mode"], "browser_capture")

    def test_browser_conversion_failure_cleans_up_without_success(self):
        closed = []

        @contextmanager
        def capture(*_args, **_kwargs):
            try:
                yield "Test", [(PREVIEW, GLB)]
            finally:
                closed.append(True)

        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "model.glb"
            with (
                patch.object(browser_capture, "capture_glbs", side_effect=capture),
                patch.object(glb_compat, "convert", side_effect=ValueError("conversion failed")),
                patch.object(grabber, "log") as log,
            ):
                self.assertEqual(grabber.main([PRODUCT, "--browser", "--blender-compatible", "-o", str(out)]), 1)
            self.assertFalse(out.exists())
            self.assertFalse(out.with_suffix(".json").exists())
            self.assertEqual(closed, [True])
            self.assertFalse(any("Completed:" in call.args[0] for call in log.call_args_list))

    def test_multiple_browser_assets_require_selection_in_noninteractive_mode(self):
        @contextmanager
        def capture(*_args, **_kwargs):
            yield "Test", [(PREVIEW, GLB), (PREVIEW + "/second", GLB)]

        with (
            patch.object(browser_capture, "capture_glbs", side_effect=capture),
            patch.object(grabber.sys.stdin, "isatty", return_value=False),
            patch.object(grabber, "save_standard_asset") as save,
        ):
            self.assertEqual(grabber.main([PRODUCT, "--browser"]), 1)
        save.assert_not_called()

    def test_candidate_probe(self):
        self.assertTrue(browser_capture.should_probe("https://example.com/mesh", "xhr", {"content-type": "model/gltf-binary"}))
        self.assertTrue(browser_capture.should_probe("https://example.com/mesh", "fetch", {"content-type": "application/octet-stream"}))
        self.assertFalse(browser_capture.should_probe("https://example.com/image", "image", {"content-type": "image/png"}))
        self.assertFalse(browser_capture.should_probe("https://example.com/mesh.glb", "fetch", {"content-length": "999999999"}))

    @unittest.skipUnless(os.getenv("GLB_BROWSER_TEST") == "1", "set GLB_BROWSER_TEST=1 to run Chromium integration test")
    def test_browser_captures_extensionless_glb_after_click(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path in {"/mesh?private=not-for-report", "/mesh-two"}:
                    data, mime = GLB, "application/octet-stream"
                elif self.path == "/":
                    data = (
                        b'<title>Test viewer</title><button onclick="fetch(\'/mesh?private=not-for-report\');'
                        b'setTimeout(() => fetch(\'/mesh-two\'), 650)">View in 3D</button>'
                    )
                    mime = "text/html"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                start = time.monotonic()
                with browser_capture.capture_glbs(
                    url, 20, 10, True, print, grabber.validate_glb_data, headless=True
                ) as (title, captured):
                    self.assertLess(time.monotonic() - start, 15)
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(title, "Test viewer")
        self.assertEqual(captured, [(url + "/mesh", GLB), (url + "/mesh-two", GLB)])


if __name__ == "__main__":
    unittest.main()
