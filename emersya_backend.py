from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import math
import os
import re
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


VERSION = "1.1.0"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) VitraEmersyaExtractor/1.1"


def log(message: str) -> None:
    print(message, flush=True)


def safe_name(value: str, fallback: str = "model") -> str:
    value = html.unescape(value).strip()
    value = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", value)
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return value[:100] or fallback


class Downloader:
    def __init__(self, timeout: int = 45):
        self.timeout = timeout

    def get(self, url: str) -> bytes:
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "*/*",
                "Referer": "https://www.vitra.com/",
            },
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            data = response.read()
            if data.startswith(b"\x1f\x8b"):
                data = gzip.decompress(data)
            return data

    def text(self, url: str) -> str:
        data = self.get(url)
        return data.decode("utf-8", errors="replace")

    def save(self, url: str, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.get(url))


class Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def u8(self) -> int:
        value = self.data[self.pos]
        self.pos += 1
        return value

    def u16(self) -> int:
        value = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return value

    def i32(self) -> int:
        value = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return value

    def u32(self) -> int:
        value = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return value

    def string(self) -> str:
        size = self.u32()
        if size == 0xFFFFFFFF:
            return ""
        value = self.data[self.pos : self.pos + size].decode("utf-8", errors="replace")
        self.pos += size
        return value.rstrip("\0")

    def f32s(self, count: int) -> tuple[float, ...]:
        values = struct.unpack_from(f"<{count}f", self.data, self.pos)
        self.pos += count * 4
        return values

    def i32s(self, count: int) -> tuple[int, ...]:
        values = struct.unpack_from(f"<{count}i", self.data, self.pos)
        self.pos += count * 4
        return values


@dataclass
class Geometry:
    geometry_id: int
    name: str
    vertices: tuple[float, ...]
    normals: tuple[float, ...]
    faces: tuple[int, ...]
    poly_size: int
    uvs: dict[int, tuple[float, ...]]
    source_file: str = ""


@dataclass
class Article:
    code: str
    routing_code: str
    furniture_path: str


def parse_geometry(reader: Reader, version: int) -> Geometry:
    geometry_id = reader.i32()
    name = reader.string()
    buffer_count = reader.u32() if version >= 0xFF000018 else 1
    if buffer_count != 1:
        raise ValueError(f"暂不支持多数据缓冲区网格 / Multi-buffer meshes are not supported: {name} ({buffer_count})")
    vertex_count = reader.i32()
    face_count = reader.i32()
    poly_size = reader.u8()
    uv_flags = reader.u8()
    reader.u16()
    vertices = reader.f32s(vertex_count * 3)
    normals = reader.f32s(vertex_count * 3)
    if uv_flags >= 128:
        reader.f32s(vertex_count * 3)
        uv_flags -= 128
    uvs: dict[int, tuple[float, ...]] = {}
    for _ in range(uv_flags):
        uv_set = reader.i32()
        uvs[uv_set] = reader.f32s(vertex_count * 2)
    faces = reader.i32s(face_count * poly_size)
    return Geometry(geometry_id, name, vertices, normals, faces, poly_size, uvs)


def parse_emersya_mesh(data: bytes, source_file: str = "") -> tuple[int, list[Geometry]]:
    reader = Reader(data)
    version = reader.u32()
    compression = reader.i32() if version >= 0xFF000020 else 0
    if compression:
        raise ValueError(
            f"此网格使用 Draco 压缩模式 {compression}；当前版本仅支持未压缩 Emersya 网格 / This mesh uses Draco compression mode {compression}; only uncompressed Emersya meshes are supported."
        )
    geometries = [parse_geometry(reader, version) for _ in range(reader.u32())]
    for geometry in geometries:
        geometry.source_file = source_file

    # Consume polylist data so malformed or unsupported files fail clearly.
    polylist_count = reader.u32()
    for _ in range(polylist_count):
        reader.i32()
        if version >= 0xFF000018:
            list_count = reader.u32()
            if list_count != 0xFFFFFFFF:
                for _ in range(list_count):
                    list_type = reader.u32() if version >= 0xFF000022 else 0
                    count = reader.u32()
                    if list_type == 0:
                        reader.i32s(count)
                    elif list_type != 1:
                        raise ValueError(f"未知的 Emersya polylist 类型 / Unknown Emersya polylist type: {list_type}")
            edge_count = reader.u32()
            if edge_count != 0xFFFFFFFF:
                for _ in range(edge_count):
                    count = reader.u32()
                    if count != 0xFFFFFFFF:
                        reader.i32s(count)
        else:
            count = reader.u32()
            reader.i32s(count)
            edge_count = reader.u32()
            if edge_count != 0xFFFFFFFF:
                reader.i32s(edge_count)
    if reader.pos != len(data):
        raise ValueError(f"网格解析未到文件末尾 / Mesh parser did not reach end of file: {reader.pos}/{len(data)}")
    return version, geometries


def triangulate(geometry: Geometry) -> tuple[int, ...]:
    triangles: list[int] = []
    for start in range(0, len(geometry.faces), geometry.poly_size):
        polygon = [i for i in geometry.faces[start : start + geometry.poly_size] if i >= 0]
        if len(polygon) > 2 and polygon[-1] == polygon[0]:
            polygon.pop()
        cleaned: list[int] = []
        for index in polygon:
            if not cleaned or cleaned[-1] != index:
                cleaned.append(index)
        if len(cleaned) >= 3:
            for corner in range(1, len(cleaned) - 1):
                triangles.extend((cleaned[0], cleaned[corner], cleaned[corner + 1]))
    return tuple(triangles)


def numeric_bounds(values: tuple[float, ...], width: int = 3) -> tuple[list[float], list[float]]:
    minimum = [math.inf] * width
    maximum = [-math.inf] * width
    for i in range(0, len(values), width):
        for axis in range(width):
            minimum[axis] = min(minimum[axis], values[i + axis])
            maximum[axis] = max(maximum[axis], values[i + axis])
    return minimum, maximum


def choose_scale(geometries: list[Geometry], scale_setting: str) -> float:
    if scale_setting != "auto":
        return float(scale_setting)
    max_extent = 0.0
    for geometry in geometries:
        minimum, maximum = numeric_bounds(geometry.vertices)
        max_extent = max(max_extent, *(maximum[i] - minimum[i] for i in range(3)))
    if max_extent > 500:
        return 0.001
    if max_extent > 20:
        return 0.01
    return 1.0


def pad4(data: bytearray, fill: int = 0) -> None:
    while len(data) % 4:
        data.append(fill)


def material_for_name(name: str) -> tuple[str, tuple[float, float, float, float], float, float]:
    lowered = name.lower()
    if any(token in lowered for token in ("chrome", "metal", "steel", "nickel", "aluminium", "aluminum")):
        return "Metal", (0.72, 0.74, 0.77, 1.0), 0.9, 0.22
    if any(token in lowered for token in ("glass", "transparent")):
        return "Glass-like", (0.85, 0.9, 0.95, 0.35), 0.0, 0.08
    return "Main material", (0.9, 0.9, 0.88, 1.0), 0.0, 0.3


def write_glb(geometries: list[Geometry], output: Path, scale_setting: str) -> dict:
    scale = choose_scale(geometries, scale_setting)
    binary = bytearray()
    gltf: dict = {
        "asset": {"version": "2.0", "generator": f"Vitra Emersya Extractor {VERSION}"},
        "scene": 0,
        "scenes": [{"name": output.stem, "nodes": []}],
        "nodes": [],
        "meshes": [],
        "materials": [],
        "buffers": [{"byteLength": 0}],
        "bufferViews": [],
        "accessors": [],
    }
    material_indices: dict[tuple, int] = {}
    mesh_report = []

    for geometry in geometries:
        positions_list: list[float] = []
        normals_list: list[float] = []
        for i in range(0, len(geometry.vertices), 3):
            x, depth, height = geometry.vertices[i : i + 3]
            nx, ndepth, nheight = geometry.normals[i : i + 3]
            positions_list.extend((x * scale, height * scale, -depth * scale))
            normals_list.extend((nx, nheight, -ndepth))
        positions = tuple(positions_list)
        normals = tuple(normals_list)
        indices = triangulate(geometry)
        if not positions or not indices:
            continue

        pos_offset = len(binary)
        binary.extend(struct.pack(f"<{len(positions)}f", *positions))
        pad4(binary)
        pos_view = len(gltf["bufferViews"])
        gltf["bufferViews"].append(
            {"buffer": 0, "byteOffset": pos_offset, "byteLength": len(positions) * 4, "target": 34962}
        )
        pos_min, pos_max = numeric_bounds(positions)
        pos_accessor = len(gltf["accessors"])
        gltf["accessors"].append(
            {
                "bufferView": pos_view,
                "componentType": 5126,
                "count": len(positions) // 3,
                "type": "VEC3",
                "min": pos_min,
                "max": pos_max,
            }
        )

        normal_offset = len(binary)
        binary.extend(struct.pack(f"<{len(normals)}f", *normals))
        pad4(binary)
        normal_view = len(gltf["bufferViews"])
        gltf["bufferViews"].append(
            {"buffer": 0, "byteOffset": normal_offset, "byteLength": len(normals) * 4, "target": 34962}
        )
        normal_accessor = len(gltf["accessors"])
        gltf["accessors"].append(
            {
                "bufferView": normal_view,
                "componentType": 5126,
                "count": len(normals) // 3,
                "type": "VEC3",
            }
        )

        max_index = max(indices)
        index_format, component_type, index_size = (
            ("H", 5123, 2) if max_index <= 65535 else ("I", 5125, 4)
        )
        index_offset = len(binary)
        binary.extend(struct.pack(f"<{len(indices)}{index_format}", *indices))
        pad4(binary)
        index_view = len(gltf["bufferViews"])
        gltf["bufferViews"].append(
            {"buffer": 0, "byteOffset": index_offset, "byteLength": len(indices) * index_size, "target": 34963}
        )
        index_accessor = len(gltf["accessors"])
        gltf["accessors"].append(
            {
                "bufferView": index_view,
                "componentType": component_type,
                "count": len(indices),
                "type": "SCALAR",
                "min": [min(indices)],
                "max": [max_index],
            }
        )

        material_description = material_for_name(geometry.name)
        if material_description not in material_indices:
            material_index = len(gltf["materials"])
            material_indices[material_description] = material_index
            material_name, color, metallic, roughness = material_description
            material = {
                "name": material_name,
                "pbrMetallicRoughness": {
                    "baseColorFactor": list(color),
                    "metallicFactor": metallic,
                    "roughnessFactor": roughness,
                },
            }
            if color[3] < 1:
                material.update({"alphaMode": "BLEND", "doubleSided": True})
            gltf["materials"].append(material)
        material_index = material_indices[material_description]

        mesh_index = len(gltf["meshes"])
        node_index = len(gltf["nodes"])
        gltf["meshes"].append(
            {
                "name": geometry.name,
                "primitives": [
                    {
                        "attributes": {"POSITION": pos_accessor, "NORMAL": normal_accessor},
                        "indices": index_accessor,
                        "material": material_index,
                        "mode": 4,
                    }
                ],
            }
        )
        gltf["nodes"].append({"name": geometry.name, "mesh": mesh_index})
        gltf["scenes"][0]["nodes"].append(node_index)
        mesh_report.append(
            {
                "name": geometry.name,
                "source_file": geometry.source_file,
                "vertices": len(positions) // 3,
                "triangles": len(indices) // 3,
                "bounds_m": {"min": pos_min, "max": pos_max},
            }
        )

    if not gltf["meshes"]:
        raise ValueError("筛选后没有可写入 GLB 的网格 / No GLB-compatible mesh remains after filtering.")
    gltf["buffers"][0]["byteLength"] = len(binary)
    json_bytes = bytearray(json.dumps(gltf, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    pad4(json_bytes, 0x20)
    pad4(binary)
    total_length = 12 + 8 + len(json_bytes) + 8 + len(binary)
    with output.open("wb") as stream:
        stream.write(struct.pack("<4sII", b"glTF", 2, total_length))
        stream.write(struct.pack("<I4s", len(json_bytes), b"JSON"))
        stream.write(json_bytes)
        stream.write(struct.pack("<I4s", len(binary), b"BIN\0"))
        stream.write(binary)
    return {"scale_applied": scale, "glb_bytes": output.stat().st_size, "meshes": mesh_report}


def parse_index(text: str) -> dict[str, Article]:
    articles: dict[str, Article] = {}
    for line in text.splitlines():
        parts = line.strip().split(";")
        if len(parts) == 3 and parts[0] and parts[1] and parts[2]:
            articles[parts[0]] = Article(parts[0], parts[1], parts[2])
    return articles


def find_title(page: str) -> str:
    match = re.search(r"<title>(.*?)</title>", page, flags=re.I | re.S)
    if not match:
        return "Vitra model"
    title = re.sub(r"\s*\|.*$", "", html.unescape(match.group(1))).strip()
    return title or "Vitra model"


def find_furniture_code(url: str, page: str) -> str:
    match = re.search(r"/furnitureConfigurator/([A-Z0-9]+)", url, flags=re.I)
    if not match:
        match = re.search(r"https?://emersya\.com/furnitureConfigurator/([A-Z0-9]+)", page, flags=re.I)
    if not match:
        raise ValueError("页面中没有找到 Emersya furnitureConfigurator 编码 / No Emersya furnitureConfigurator code was found in the page.")
    return match.group(1).upper()


def parse_configurator_page(page: str) -> tuple[str, str]:
    index_match = re.search(r"https://cdn\.emersya\.com/cl/[^\"']+/furniture/index\?date=\d+", page)
    if not index_match:
        raise ValueError("没有找到 Emersya 商品索引地址 / Emersya furniture index URL was not found.")
    server_match = re.search(r"serverName\s*=|new ofmlMaster", page)
    return html.unescape(index_match.group(0)), "emersya.com" if server_match else "emersya.com"


def select_article(
    articles: dict[str, Article],
    source_page: str,
    source_url: str,
    sku: str | None,
    interactive: bool,
) -> Article:
    if sku:
        if sku not in articles:
            raise ValueError(f"SKU {sku} 不在配置器索引中 / SKU {sku} is not in the configurator index.")
        return articles[sku]
    candidates = [article for code, article in articles.items() if code in source_page]
    source_path = urllib.parse.urlparse(source_url).path.rstrip("/")
    page_specific: list[Article] = []
    if source_path:
        for article in candidates:
            start = 0
            while True:
                position = source_page.find(article.code, start)
                if position < 0:
                    break
                context = source_page[max(0, position - 120) : position + 400]
                if source_path in context:
                    page_specific.append(article)
                    break
                start = position + len(article.code)
    if page_specific:
        candidates = page_specific
    if not candidates:
        groups: dict[tuple[str, str], Article] = {}
        for article in articles.values():
            groups.setdefault((article.routing_code, article.furniture_path), article)
        if len(groups) == 1:
            return next(iter(groups.values()))
        if not interactive:
            raise ValueError("无法从页面自动确定 SKU；请使用 --sku 指定商品编号 / Could not determine the SKU automatically; specify it with --sku.")
        log("\n未能自动确定 SKU。请输入产品 SKU（通常为 8 位商品编号）/ Could not determine the SKU. Enter the product SKU (usually 8 digits):")
        chosen = input("> ").strip()
        if chosen not in articles:
            raise ValueError(f"SKU {chosen} 不在配置器索引中 / SKU {chosen} is not in the configurator index.")
        return articles[chosen]
    candidates.sort(key=lambda item: item.code)
    return candidates[0]


def route_settings(downloader: Downloader, routing_code: str) -> dict:
    url = f"https://emersya.com/jsonShowcase/{routing_code}?domain=emersya.com"
    payload = json.loads(downloader.text(url))
    data = payload.get("resultSet", {}).get("data", [])
    if not data:
        raise ValueError(f"jsonShowcase 没有返回场景 / jsonShowcase returned no scene: {routing_code}")
    return data[0]


def find_model_paths(project_data: bytes) -> list[str]:
    text = project_data.decode("latin-1", errors="ignore")
    paths = re.findall(
        r"([A-Za-z0-9_-]+/(?:m|p)/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+)",
        text,
    )
    return list(dict.fromkeys(paths))


def add_loading_date(url: str, loading_date: object) -> str:
    if not loading_date or "date=" in url:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}date={urllib.parse.quote(str(loading_date))}"


def article_values(furniture_text: str, sku: str) -> list[str]:
    for line in furniture_text.splitlines():
        if line.startswith(sku + ";"):
            return re.findall(r"='([^']+)'", line)
    return []


def auto_filter_geometries(geometries: list[Geometry], values: list[str]) -> tuple[list[Geometry], str | None]:
    product_geometries = [
        geometry
        for geometry in geometries
        if not re.search(r"(?:^|_)emersya_ground(?:_|$)", geometry.name, flags=re.I)
    ]
    removed_environment = bool(product_geometries) and len(product_geometries) < len(geometries)
    if removed_environment:
        geometries = product_geometries
    if len(geometries) <= 2:
        return geometries, "environment geometry" if removed_environment else None
    for value in values:
        if len(value) > 24:
            continue
        pattern = re.compile(rf"(?:^|_){re.escape(value.lower())}(?:_|$)")
        selected = [geometry for geometry in geometries if pattern.search(geometry.name.lower())]
        if selected and len(selected) < len(geometries):
            return selected, value
    return geometries, "environment geometry" if removed_environment else None


def filter_geometries(geometries: list[Geometry], expression: str | None) -> list[Geometry]:
    if not expression:
        return geometries
    pattern = re.compile(expression, flags=re.I)
    selected = [geometry for geometry in geometries if pattern.search(geometry.name)]
    if not selected:
        names = "\n".join("  - " + geometry.name for geometry in geometries)
        raise ValueError(f"--filter 没有匹配任何网格 / --filter matched no meshes. 可用网格 / Available meshes:\n{names}")
    return selected


def deduplicate_geometries(geometries: list[Geometry]) -> list[Geometry]:
    unique: list[Geometry] = []
    seen: set[bytes] = set()
    for geometry in geometries:
        digest = hashlib.sha256(geometry.name.encode("utf-8"))
        digest.update(struct.pack(f"<{len(geometry.vertices)}f", *geometry.vertices))
        digest.update(struct.pack(f"<{len(geometry.normals)}f", *geometry.normals))
        digest.update(struct.pack(f"<{len(geometry.faces)}i", *geometry.faces))
        for uv_set in sorted(geometry.uvs):
            values = geometry.uvs[uv_set]
            digest.update(struct.pack("<i", uv_set))
            digest.update(struct.pack(f"<{len(values)}f", *values))
        fingerprint = digest.digest()
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        unique.append(geometry)
    return unique


def validate_glb(path: Path) -> None:
    data = path.read_bytes()
    if len(data) < 20:
        raise ValueError("GLB 文件过短 / GLB file is too short.")
    magic, version, total = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total != len(data):
        raise ValueError("GLB 文件头验证失败 / GLB header validation failed.")
    json_length, json_type = struct.unpack_from("<I4s", data, 12)
    if json_type != b"JSON":
        raise ValueError("GLB JSON 块缺失 / GLB JSON chunk is missing.")
    json.loads(data[20 : 20 + json_length])


def extract_from_url(args: argparse.Namespace) -> Path:
    downloader = Downloader(args.timeout)
    source_url = args.url
    log(f"读取页面 / Reading page: {source_url}")
    source_page = downloader.text(source_url)
    title = find_title(source_page)
    furniture_code = find_furniture_code(source_url, source_page)

    configurator_url = f"https://emersya.com/furnitureConfigurator/{furniture_code}"
    configurator_page = source_page if "emersya.com" in urllib.parse.urlparse(source_url).netloc else downloader.text(configurator_url)
    index_url, _ = parse_configurator_page(configurator_page)
    index_text = downloader.text(index_url)
    articles = parse_index(index_text)
    article = select_article(articles, source_page, source_url, args.sku, args.interactive)
    log(f"使用 SKU / Using SKU: {article.code} | 场景 / Scene: {article.routing_code}")

    settings = route_settings(downloader, article.routing_code)
    project_url = settings.get("projectPath")
    if not project_url:
        raise ValueError("场景清单没有 projectPath / Scene settings contain no projectPath.")
    output_root = Path(args.output).resolve() if args.output else Path.cwd() / safe_name(title, furniture_code)
    raw_dir = output_root / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    project_data = downloader.get(project_url)
    (raw_dir / "project.bin").write_bytes(project_data)
    log(f"项目资源 / Project asset: {project_url} ({len(project_data)} bytes)")
    model_candidates = find_model_paths(project_data)
    if not model_candidates:
        raise ValueError("项目文件中没有发现可检查的模型资源路径 / No model resource candidates were found in the project file.")

    (raw_dir / "source_page.html").write_text(source_page, encoding="utf-8")
    (raw_dir / "configurator_page.html").write_text(configurator_page, encoding="utf-8")
    (raw_dir / "furniture_index.txt").write_text(index_text, encoding="utf-8")
    (raw_dir / "route_settings.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")

    furniture_url = urllib.parse.urljoin("https://cdn.emersya.com/cl/", article.furniture_path)
    furniture_text = downloader.text(furniture_url)
    (raw_dir / "furniture.txt").write_text(furniture_text, encoding="utf-8")

    optional_downloads = {
        "project_default_graph.bin": settings.get("projectDefaultGraphPath"),
        "scenery.bin": settings.get("sceneryPath"),
        "preview.jpg": settings.get("previewImage"),
    }
    for name, url in optional_downloads.items():
        if url:
            try:
                downloader.save(url, raw_dir / name)
            except Exception as exc:
                log(f"警告 / Warning: 无法下载 / Could not download {name}: {exc}")

    all_geometries: list[Geometry] = []
    versions: list[str] = []
    model_paths: list[str] = []
    seen_mesh_hashes: set[bytes] = set()
    loading_date = settings.get("loadingDate")
    project_asset_count = sum("/p/" in path for path in model_candidates)
    if project_asset_count:
        log(f"检查项目内资源 / Checking project assets: {project_asset_count}（自动识别网格 / detecting meshes automatically）")
    for model_path in model_candidates:
        base_url = urllib.parse.urljoin("https://cdn.emersya.com/cl/", model_path)
        mesh_url = add_loading_date(base_url + ".bin", loading_date)
        model_code = model_path.split("/")[-1]
        try:
            mesh_data = downloader.get(mesh_url)
        except urllib.error.HTTPError as exc:
            if "/p/" in model_path and exc.code in (403, 404):
                continue
            raise
        try:
            version, geometries = parse_emersya_mesh(mesh_data, f"{model_code}.bin")
        except (ValueError, IndexError, struct.error):
            if "/p/" in model_path:
                continue
            raise

        mesh_hash = hashlib.sha256(mesh_data).digest()
        if mesh_hash in seen_mesh_hashes:
            log(f"跳过重复网格资源 / Skipping duplicate mesh asset: {model_code}")
            continue
        seen_mesh_hashes.add(mesh_hash)

        model_paths.append(model_path)
        index = len(model_paths)
        mesh_file = raw_dir / f"mesh_{index}_{model_code}.bin"
        mesh_file.write_bytes(mesh_data)
        log(f"发现网格 / Mesh found {index}: {model_code} ({len(mesh_data)} bytes)")
        if "/m/" in model_path:
            graph_url = add_loading_date(base_url + "_GS.bin", loading_date)
            graph_file = raw_dir / f"mesh_{index}_{model_code}_GS.bin"
            try:
                downloader.save(graph_url, graph_file)
            except Exception as exc:
                log(f"警告 / Warning: 无法下载网格图 / Could not download mesh graph {model_code}: {exc}")
        versions.append(hex(version))
        all_geometries.extend(geometries)

    if not model_paths:
        raise ValueError("已检查项目资源，但没有找到可解析的 Emersya 网格文件 / Project assets were checked, but no parseable Emersya mesh was found.")

    values = article_values(furniture_text, article.code)
    selected, automatic_value = auto_filter_geometries(all_geometries, values)
    selected = filter_geometries(selected, args.filter)
    before_deduplication = len(selected)
    selected = deduplicate_geometries(selected)
    if len(selected) < before_deduplication:
        log(f"移除重复网格 / Removed duplicate meshes: {before_deduplication - len(selected)}")
    if automatic_value:
        log(f"自动按商品参数筛选网格 / Automatic product-parameter mesh filter: {automatic_value}")
    log("输出网格 / Output meshes:")
    for geometry in selected:
        log(f"  - {geometry.name}")

    output_root.mkdir(parents=True, exist_ok=True)
    glb_path = output_root / (safe_name(title, furniture_code) + ".glb")
    report = {
        "tool_version": VERSION,
        "source_url": source_url,
        "configurator_url": configurator_url,
        "furniture_code": furniture_code,
        "sku": article.code,
        "routing_code": article.routing_code,
        "model_candidates": model_candidates,
        "model_paths": model_paths,
        "binary_versions": versions,
        "available_geometries": [geometry.name for geometry in all_geometries],
        "selected_geometries": [geometry.name for geometry in selected],
        "automatic_filter_value": automatic_value,
        "manual_filter": args.filter,
        "notice": "Geometry and normals originate from the viewer asset. Basic GLB PBR materials are reconstructed.",
    }
    report.update(write_glb(selected, glb_path, args.scale))
    validate_glb(glb_path)
    (output_root / "extraction_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (output_root / "README.txt").write_text(
        "\n".join(
            [
                f"Vitra / Emersya model extracted with Vitra Emersya Extractor {VERSION}",
                f"Source: {source_url}",
                f"SKU: {article.code}",
                f"GLB: {glb_path.name}",
                "",
                "Geometry and source normals come from the original viewer asset.",
                "Basic GLB PBR materials are reconstructed by the tool.",
                "Use downloaded assets subject to the rights and terms of their owners.",
            ]
        ),
        encoding="utf-8",
    )
    return glb_path


def convert_local(args: argparse.Namespace) -> Path:
    mesh_path = Path(args.local_mesh).resolve()
    version, geometries = parse_emersya_mesh(mesh_path.read_bytes(), mesh_path.name)
    selected = filter_geometries(geometries, args.filter)
    output = Path(args.output).resolve() if args.output else mesh_path.with_suffix(".glb")
    if output.is_dir():
        output = output / (mesh_path.stem + ".glb")
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {"binary_version": hex(version), "selected_geometries": [item.name for item in selected]}
    report.update(write_glb(selected, output, args.scale))
    validate_glb(output)
    output.with_suffix(".json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return output


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="VitraEmersyaExtractor",
        description="Download Vitra/Emersya viewer assets and convert supported meshes to GLB.",
    )
    parser.add_argument("url", nargs="?", help="Vitra product URL or Emersya furnitureConfigurator URL")
    parser.add_argument("-o", "--output", help="Output folder (URL mode) or GLB file (local mode)")
    parser.add_argument("--sku", help="Explicit product SKU/article code")
    parser.add_argument("--filter", help="Case-insensitive regular expression used to select geometry names")
    parser.add_argument("--scale", default="auto", help="Coordinate scale, e.g. 0.01; default: auto")
    parser.add_argument("--timeout", type=int, default=45, help="Network timeout in seconds")
    parser.add_argument("--local-mesh", help="Convert an already downloaded Emersya mesh .bin")
    parser.add_argument("--version", action="version", version=VERSION)
    return parser


def interactive_arguments(args: argparse.Namespace) -> argparse.Namespace:
    args.interactive = not args.url and not args.local_mesh
    if args.interactive:
        log(f"Vitra / Emersya 3D 模型提取器 / 3D Model Extractor v{VERSION}\n")
        args.url = input("粘贴 Vitra 产品页或 Emersya 配置器链接 / Paste a Vitra product or Emersya configurator URL:\n> ").strip()
        if not args.url:
            raise ValueError("没有输入链接 / No URL was entered.")
        output = input("输出文件夹（留空使用当前目录）/ Output folder (blank: current folder):\n> ").strip()
        if output:
            args.output = output
    return args


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = interactive_arguments(parser.parse_args(argv))
    try:
        if args.local_mesh:
            output = convert_local(args)
        else:
            output = extract_from_url(args)
        log(f"\n完成 / Completed: {output}")
        return 0
    except KeyboardInterrupt:
        log("\n已取消 / Cancelled.")
        return 130
    except Exception as exc:
        log(f"\n错误 / Error: {exc}")
        if os.environ.get("VITRA_EXTRACTOR_DEBUG"):
            raise
        return 1
    finally:
        if getattr(args, "interactive", False):
            input("\n按 Enter 关闭窗口 / Press Enter to close…")


if __name__ == "__main__":
    raise SystemExit(main())
