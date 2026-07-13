from __future__ import annotations

import argparse
import base64
import gzip
import html
import json
import mimetypes
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import emersya_backend


VERSION = "1.1.0"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)
MAX_SCRIPT_BYTES = 12 * 1024 * 1024
MAX_SCRIPTS = 20


def log(message: str) -> None:
    print(message, flush=True)


def safe_name(value: str, fallback: str = "model") -> str:
    value = html.unescape(value).strip()
    value = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", value)
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return value[:100] or fallback


def pad4(data: bytearray, fill: int = 0) -> None:
    while len(data) % 4:
        data.append(fill)


@dataclass(frozen=True)
class AssetCandidate:
    url: str
    kind: str
    source: str


class Downloader:
    def __init__(self, timeout: int = 45):
        self.timeout = timeout

    def get(self, url: str, referer: str | None = None) -> tuple[bytes, str, str]:
        headers = {
            "User-Agent": BROWSER_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-GB,en;q=0.9",
            "Cache-Control": "no-cache",
            "Upgrade-Insecure-Requests": "1",
        }
        if referer:
            headers["Referer"] = referer
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = response.read()
                if data.startswith(b"\x1f\x8b"):
                    data = gzip.decompress(data)
                return data, response.geturl(), response.headers.get_content_type()
        except urllib.error.HTTPError as exc:
            if exc.code != 403:
                raise
            return self.get_with_curl(url, referer, exc)

    def get_with_curl(
        self,
        url: str,
        referer: str | None,
        original_error: Exception,
    ) -> tuple[bytes, str, str]:
        curl = shutil.which("curl.exe") or shutil.which("curl")
        if not curl:
            raise original_error
        marker = b"\n__UNIVERSAL_GLB_GRABBER_META__"
        command = [
            curl,
            "-L",
            "--fail",
            "--silent",
            "--show-error",
            "--compressed",
            "--max-time",
            str(self.timeout),
            "-A",
            BROWSER_USER_AGENT,
            "-H",
            "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "-H",
            "Accept-Language: en-GB,en;q=0.9",
            "-H",
            "Cache-Control: no-cache",
            "-H",
            "Upgrade-Insecure-Requests: 1",
        ]
        if referer:
            command.extend(["-e", referer])
        command.extend(
            ["-w", marker.decode("ascii") + "%{url_effective}\t%{content_type}", url]
        )
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=self.timeout + 5,
            creationflags=creationflags,
        )
        if completed.returncode:
            message = completed.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"curl 请求失败 / curl request failed: {message or completed.returncode}") from original_error
        marker_position = completed.stdout.rfind(marker)
        if marker_position < 0:
            raise RuntimeError("curl 响应缺少状态信息 / curl response metadata is missing.") from original_error
        data = completed.stdout[:marker_position]
        metadata = completed.stdout[marker_position + len(marker) :].decode("utf-8", errors="replace")
        final_url, _, content_type = metadata.partition("\t")
        mime = content_type.split(";", 1)[0].strip() or "application/octet-stream"
        return data, final_url or url, mime

    def text(self, url: str, referer: str | None = None) -> tuple[str, str]:
        data, final_url, _ = self.get(url, referer)
        return data.decode("utf-8", errors="replace"), final_url


def decode_data_uri(uri: str) -> tuple[bytes, str]:
    match = re.fullmatch(r"data:([^,;]*)(;base64)?,(.*)", uri, flags=re.I | re.S)
    if not match:
        raise ValueError("无效的 data URI / Invalid data URI.")
    mime = match.group(1) or "application/octet-stream"
    payload = match.group(3)
    if match.group(2):
        return base64.b64decode(payload), mime
    return urllib.parse.unquote_to_bytes(payload), mime


def normalized_embedded_text(text: str) -> str:
    return (
        html.unescape(text)
        .replace("\\/", "/")
        .replace("\\u002F", "/")
        .replace("\\u002f", "/")
        .replace("\\u003A", ":")
        .replace("\\u003a", ":")
        .replace("&amp;", "&")
    )


def find_asset_candidates(text: str, base_url: str, source: str) -> list[AssetCandidate]:
    text = normalized_embedded_text(text)
    pattern = re.compile(
        r"(?P<url>(?:https?:)?//[^\s\"'<>]+?\.(?P<kind>glb|gltf)(?:\?[^\s\"'<>]*)?"
        r"|(?:\.\.?/|/)[^\s\"'<>]+?\.(?P<relkind>glb|gltf)(?:\?[^\s\"'<>]*)?)",
        flags=re.I,
    )
    results: list[AssetCandidate] = []
    seen: set[str] = set()
    for match in pattern.finditer(text):
        raw = match.group("url").rstrip("),];}")
        if raw.startswith("//"):
            raw = urllib.parse.urlparse(base_url).scheme + ":" + raw
        url = urllib.parse.urljoin(base_url, raw)
        if url in seen:
            continue
        seen.add(url)
        results.append(AssetCandidate(url, (match.group("kind") or match.group("relkind")).lower(), source))
    return results


def find_script_urls(page: str, page_url: str) -> list[str]:
    page = normalized_embedded_text(page)
    urls: list[str] = []
    for match in re.finditer(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", page, flags=re.I):
        url = urllib.parse.urljoin(page_url, match.group(1))
        if url not in urls:
            urls.append(url)
    return urls[:MAX_SCRIPTS]


def find_title(page: str, url: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", page, flags=re.I | re.S)
    if match:
        title = re.sub(r"<[^>]+>", "", html.unescape(match.group(1))).strip()
        if title:
            return title
    stem = Path(urllib.parse.urlparse(url).path).stem
    return stem or "downloaded_model"


def scan_page(
    downloader: Downloader,
    page_url: str,
    scan_scripts: bool,
    stop_on_emersya: bool = False,
) -> tuple[str, str, list[AssetCandidate]]:
    page, final_url = downloader.text(page_url)
    candidates = find_asset_candidates(page, final_url, "page")
    if stop_on_emersya and looks_like_emersya(final_url, page):
        return page, final_url, candidates
    if scan_scripts:
        for script_url in find_script_urls(page, final_url):
            try:
                data, resolved, _ = downloader.get(script_url, final_url)
            except Exception as exc:
                log(f"警告 / Warning: 无法读取脚本 / Could not read script {script_url}: {exc}")
                continue
            if len(data) > MAX_SCRIPT_BYTES:
                log(f"跳过过大的脚本 / Skipping oversized script: {resolved} ({len(data)} bytes)")
                continue
            script_candidates = find_asset_candidates(
                data.decode("utf-8", errors="replace"), resolved, f"script: {resolved}"
            )
            known = {candidate.url for candidate in candidates}
            candidates.extend(candidate for candidate in script_candidates if candidate.url not in known)
    return page, final_url, candidates


def validate_glb_data(data: bytes) -> None:
    if len(data) < 20:
        raise ValueError("GLB 文件过短 / GLB file is too short.")
    magic, version, total = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total != len(data):
        raise ValueError("GLB 文件头或长度无效 / Invalid GLB header or length.")


def choose_output_path(output: str | None, name: str) -> Path:
    if output:
        path = Path(output).resolve()
        if path.suffix.lower() == ".glb":
            path.parent.mkdir(parents=True, exist_ok=True)
            return path
        path.mkdir(parents=True, exist_ok=True)
        return path / (safe_name(name) + ".glb")
    path = Path.cwd() / (safe_name(name) + ".glb")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def write_glb_document(document: dict, binary: bytearray, output: Path) -> None:
    document["buffers"] = [{"byteLength": len(binary)}]
    json_bytes = bytearray(json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    pad4(json_bytes, 0x20)
    pad4(binary)
    document["buffers"][0]["byteLength"] = len(binary)
    json_bytes = bytearray(json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    pad4(json_bytes, 0x20)
    total = 12 + 8 + len(json_bytes) + 8 + len(binary)
    with output.open("wb") as stream:
        stream.write(struct.pack("<4sII", b"glTF", 2, total))
        stream.write(struct.pack("<I4s", len(json_bytes), b"JSON"))
        stream.write(json_bytes)
        stream.write(struct.pack("<I4s", len(binary), b"BIN\0"))
        stream.write(binary)


def load_uri(downloader: Downloader, uri: str, base_url: str) -> tuple[bytes, str, str]:
    if uri.startswith("data:"):
        data, mime = decode_data_uri(uri)
        return data, "data URI", mime
    url = urllib.parse.urljoin(base_url, uri)
    data, final_url, mime = downloader.get(url, base_url)
    return data, final_url, mime


def convert_gltf_to_glb(
    downloader: Downloader,
    gltf_data: bytes,
    gltf_url: str,
    output: Path,
) -> dict:
    try:
        document = json.loads(gltf_data.decode("utf-8-sig"))
    except Exception as exc:
        raise ValueError(f"无法解析 glTF JSON / Could not parse glTF JSON: {exc}") from exc
    if str(document.get("asset", {}).get("version", "")).split(".")[0] != "2":
        raise ValueError("目前只支持 glTF 2.x / Only glTF 2.x is supported.")

    binary = bytearray()
    buffer_offsets: list[int] = []
    resources: list[str] = []
    for buffer in document.get("buffers", []):
        uri = buffer.get("uri")
        if not uri:
            raise ValueError("外部 .gltf 中存在没有 URI 的 buffer；它可能原本属于 GLB / External .gltf contains a buffer without a URI; it may belong to a GLB.")
        data, source, _ = load_uri(downloader, uri, gltf_url)
        pad4(binary)
        buffer_offsets.append(len(binary))
        binary.extend(data)
        resources.append(source)

    for view in document.get("bufferViews", []):
        old_buffer = int(view.get("buffer", 0))
        if old_buffer >= len(buffer_offsets):
            raise ValueError(f"bufferView 引用了不存在的 buffer / bufferView references a missing buffer: {old_buffer}")
        view["byteOffset"] = buffer_offsets[old_buffer] + int(view.get("byteOffset", 0))
        view["buffer"] = 0

    buffer_views = document.setdefault("bufferViews", [])
    for image in document.get("images", []):
        uri = image.get("uri")
        if not uri:
            continue
        data, source, mime = load_uri(downloader, uri, gltf_url)
        pad4(binary)
        offset = len(binary)
        binary.extend(data)
        view_index = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(data)})
        image.pop("uri", None)
        image["bufferView"] = view_index
        if not mime or mime == "application/octet-stream":
            mime = mimetypes.guess_type(urllib.parse.urlparse(source).path)[0] or "application/octet-stream"
        image["mimeType"] = mime
        resources.append(source)

    write_glb_document(document, binary, output)
    validate_glb_data(output.read_bytes())
    return {
        "mode": "gltf_to_glb",
        "source": gltf_url,
        "resources": resources,
        "glb_bytes": output.stat().st_size,
    }


def download_standard_asset(
    downloader: Downloader,
    asset: AssetCandidate,
    output: Path,
    referer: str | None,
) -> dict:
    log(f"读取资源 / Fetching asset: {asset.url}")
    data, final_url, _ = downloader.get(asset.url, referer)
    if asset.kind == "glb":
        validate_glb_data(data)
        output.write_bytes(data)
        return {"mode": "direct_glb", "source": final_url, "glb_bytes": len(data)}
    return convert_gltf_to_glb(downloader, data, final_url, output)


def looks_like_emersya(url: str, page: str | None = None) -> bool:
    host = urllib.parse.urlparse(url).netloc.lower()
    if "vitra.com" in host or ("emersya.com" in host and "/furnitureConfigurator/" in url):
        return True
    return bool(page and re.search(r"emersya\.com/furnitureConfigurator/[A-Z0-9]+", page, flags=re.I))


def choose_candidate(
    candidates: list[AssetCandidate],
    candidate_number: int | None,
    interactive: bool,
) -> AssetCandidate:
    if not candidates:
        raise ValueError("页面及其脚本中没有发现 .glb 或 .gltf 地址 / No .glb or .gltf URL was found in the page or its scripts.")
    print_candidates(candidates)
    if candidate_number is not None:
        if not 1 <= candidate_number <= len(candidates):
            raise ValueError(f"--candidate 必须在 1 到 {len(candidates)} 之间 / --candidate must be between 1 and {len(candidates)}.")
        return candidates[candidate_number - 1]
    if interactive and len(candidates) > 1:
        choice = input("选择要下载的编号（默认 1）/ Select an asset number (default 1):\n> ").strip()
        if choice:
            try:
                return candidates[int(choice) - 1]
            except (ValueError, IndexError) as exc:
                raise ValueError("无效的资源编号 / Invalid asset number.") from exc
    if len(candidates) > 1:
        log("未指定 --candidate，默认使用第 1 个资源 / --candidate was not specified; using asset 1.")
    return candidates[0]


def candidate_description(candidate: AssetCandidate) -> str:
    labels = [candidate.kind.upper()]
    lowered = candidate.url.lower()
    if "draco" in lowered:
        labels.append("Draco")
    if "/rqp3/" in lowered:
        labels.append("高质量 / High quality")
    elif "/rqp2/" in lowered:
        labels.append("中质量 / Medium quality")
    elif "/rqp1/" in lowered:
        labels.append("低质量 / Low quality")
    return " / ".join(labels)


def print_candidates(candidates: list[AssetCandidate]) -> None:
    if not candidates:
        raise ValueError("页面及其脚本中没有发现 .glb 或 .gltf 地址 / No .glb or .gltf URL was found in the page or its scripts.")
    log("发现的标准 glTF 资源 / Standard glTF assets found:")
    for index, candidate in enumerate(candidates, start=1):
        log(f"  {index}. [{candidate_description(candidate)}] {candidate.url}")


def run_emersya(args: argparse.Namespace) -> Path:
    backend_args = argparse.Namespace(
        url=args.url,
        output=args.output,
        sku=args.sku,
        filter=args.filter,
        scale=args.scale,
        timeout=args.timeout,
        local_mesh=None,
        interactive=args.interactive,
    )
    return emersya_backend.extract_from_url(backend_args)


def run(args: argparse.Namespace) -> Path | None:
    downloader = Downloader(args.timeout)
    parsed = urllib.parse.urlparse(args.url)
    extension = Path(parsed.path).suffix.lower()
    if extension in (".glb", ".gltf"):
        kind = extension[1:]
        output = choose_output_path(args.output, Path(parsed.path).stem or "model")
        report = download_standard_asset(downloader, AssetCandidate(args.url, kind, "direct"), output, None)
    else:
        log(f"扫描页面 / Scanning page: {args.url}")
        page, final_url, candidates = scan_page(
            downloader,
            args.url,
            not args.no_scripts,
            stop_on_emersya=args.candidate is None,
        )
        if looks_like_emersya(final_url, page) and args.candidate is None:
            if args.list_only:
                log("这是受支持的 Vitra/Emersya 页面；模型路径需要解析项目文件后确定 / This is a supported Vitra/Emersya page; model paths are resolved from its project file.")
                return None
            output = run_emersya(args)
            log(f"\n完成 / Completed: {output}")
            return output
        if args.list_only:
            print_candidates(candidates)
            return None
        asset = choose_candidate(candidates, args.candidate, args.interactive)
        output = choose_output_path(args.output, find_title(page, final_url))
        report = download_standard_asset(downloader, asset, output, final_url)

    report.update({"tool": "Universal GLB Grabber", "tool_version": VERSION, "output": str(output)})
    report_path = output.with_suffix(".json")
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"\n完成 / Completed: {output}")
    return output


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="UniversalGLBGrabber",
        description="从网页提取 glTF 并输出 GLB；支持 Emersya / Find glTF assets in web pages, package them as GLB, and handle Emersya projects.",
        add_help=False,
    )
    parser._positionals.title = "位置参数 / positional arguments"
    parser._optionals.title = "选项 / options"
    parser.add_argument("-h", "--help", action="help", help="显示帮助 / Show this help message and exit")
    parser.add_argument("url", nargs="?", help="网页、.glb 或 .gltf 链接 / Web page, .glb, or .gltf URL")
    parser.add_argument("-o", "--output", help="输出文件夹或 .glb 路径 / Output folder or .glb path")
    parser.add_argument("--candidate", type=int, help="选择资源编号 / Select a discovered asset by 1-based number")
    parser.add_argument("--list", dest="list_only", action="store_true", help="只列出资源 / List assets without downloading")
    parser.add_argument("--no-scripts", action="store_true", help="不扫描外链 JavaScript / Do not scan linked JavaScript files")
    parser.add_argument("--sku", help="Vitra/Emersya 商品编号 / Vitra/Emersya article code")
    parser.add_argument("--filter", help="Emersya 网格名正则表达式 / Emersya geometry-name regular expression")
    parser.add_argument("--scale", default="auto", help="Emersya 坐标比例，默认 auto / Emersya coordinate scale; default: auto")
    parser.add_argument("--timeout", type=int, default=45, help="网络超时秒数 / Network timeout in seconds")
    parser.add_argument("--version", action="version", version=VERSION, help="显示版本 / Show version and exit")
    return parser


def interactive_arguments(args: argparse.Namespace) -> argparse.Namespace:
    args.interactive = not args.url
    if args.interactive:
        log(f"Universal GLB Grabber v{VERSION}\n")
        args.url = input("粘贴网页、GLB 或 glTF 链接 / Paste a web page, GLB, or glTF URL:\n> ").strip()
        if not args.url:
            raise ValueError("没有输入链接 / No URL was entered.")
        output = input("输出文件夹或 .glb 路径（留空使用当前目录）/ Output folder or .glb path (blank: current folder):\n> ").strip()
        if output:
            args.output = output
    return args


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    args = interactive_arguments(build_parser().parse_args(argv))
    try:
        run(args)
        return 0
    except KeyboardInterrupt:
        log("\n已取消 / Cancelled.")
        return 130
    except Exception as exc:
        log(f"\n错误 / Error: {exc}")
        if os.environ.get("GLB_GRABBER_DEBUG"):
            raise
        return 1
    finally:
        if getattr(args, "interactive", False):
            input("\n按 Enter 关闭窗口 / Press Enter to close…")


if __name__ == "__main__":
    raise SystemExit(main())
