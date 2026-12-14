"""Convert self-contained GLBs to uncompressed mesh data and PNG textures."""
from __future__ import annotations

import io
import json
import struct

DRACO = "KHR_draco_mesh_compression"
WEBP = "EXT_texture_webp"
COMPONENTS = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
MAX_BYTES = 512 * 1024 * 1024


def unpack_glb(data: bytes) -> tuple[dict, bytes]:
    if len(data) < 20 or struct.unpack_from("<4sII", data) != (b"glTF", 2, len(data)):
        raise ValueError("无效的 GLB 2.0 文件头 / Invalid GLB 2.0 header")
    chunks = {}
    offset = 12
    while offset < len(data):
        if len(data) - offset < 8:
            raise ValueError("GLB 数据块已截断 / Truncated GLB chunk")
        size, kind = struct.unpack_from("<I4s", data, offset)
        if size % 4 or offset + 8 + size > len(data) or kind in chunks:
            raise ValueError("GLB 数据块无效 / Invalid GLB chunk")
        chunks[kind] = data[offset + 8:offset + 8 + size]
        offset += 8 + size
    if list(chunks) not in ([b"JSON"], [b"JSON", b"BIN\0"]):
        raise ValueError("不支持此 GLB 数据块布局 / Unsupported GLB chunk layout")
    doc = json.loads(chunks[b"JSON"])
    if not isinstance(doc, dict) or doc.get("asset", {}).get("version") != "2.0":
        raise ValueError("无效的 glTF 2.0 文档 / Invalid glTF 2.0 document")
    return doc, chunks.get(b"BIN\0", b"")


def convert(data: bytes) -> tuple[bytes, dict]:
    if len(data) > MAX_BYTES:
        raise ValueError("输入超过 512 MiB / Input exceeds 512 MiB")
    doc, binary = unpack_glb(data)
    used = set(doc.get("extensionsUsed", [])) | set(doc.get("extensionsRequired", []))
    if used & {"EXT_meshopt_compression", "KHR_meshopt_compression", "KHR_texture_basisu", "EXT_texture_avif"}:
        raise ValueError("兼容导出不支持 Meshopt、BasisU 或 AVIF / Compatibility export does not support Meshopt, BasisU, or AVIF")
    buffers = doc.get("buffers", [])
    images = doc.get("images", [])
    if len(buffers) > 1 or any("uri" in item for item in buffers + images):
        raise ValueError("请使用内嵌贴图和缓冲区的单文件 GLB / Use a GLB with embedded images and buffers")
    size = buffers[0]["byteLength"] if buffers else 0
    if not 0 <= size <= len(binary):
        raise ValueError("GLB 二进制缓冲区已截断 / Truncated GLB binary buffer")
    binary = binary[:size]
    out = bytearray(binary)
    views = doc.setdefault("bufferViews", [])
    accessors = doc.get("accessors", [])
    writes = {}
    removed_views = set()

    def read_view(index):
        view = views[index]
        start = view.get("byteOffset", 0)
        end = start + view["byteLength"]
        if view.get("buffer") != 0 or not 0 <= start < end <= len(binary):
            raise ValueError("GLB 缓冲区范围无效 / Invalid GLB buffer view range")
        return binary[start:end]

    def append_view(payload, target=None):
        padding = -len(out) % 4
        if len(out) + padding + len(payload) > MAX_BYTES:
            raise ValueError("转换输出超过 512 MiB / Converted buffer exceeds 512 MiB")
        out.extend(b"\0" * padding)
        view = {"buffer": 0, "byteOffset": len(out), "byteLength": len(payload)}
        if target:
            view["target"] = target
        out.extend(payload)
        views.append(view)
        return len(views) - 1

    def write_accessor(index, values, target):
        acc = accessors[index]
        dtype = np.dtype(COMPONENTS[acc["componentType"]])
        width = WIDTHS[acc["type"]]
        if "sparse" in acc or values.shape != (acc["count"], width) or not np.isfinite(values).all():
            raise ValueError("不支持此 Draco accessor 布局 / Unsupported Draco accessor layout")
        if dtype.kind in "ui":
            limits = np.iinfo(dtype)
            if values.min() < limits.min or values.max() > limits.max or (
                values.dtype.kind == "f" and np.any(values != np.trunc(values))
            ):
                raise ValueError("Draco 整数值越界 / Draco integer value out of range")
        packed = values.astype(dtype)
        # Vertex attributes require four-byte alignment between elements.
        stride = ((width * dtype.itemsize + 3) // 4 * 4) if target == 34962 else width * dtype.itemsize
        if stride != width * dtype.itemsize:
            storage = np.zeros((len(packed), stride), dtype="u1")
            storage[:, :width * dtype.itemsize] = packed.view("u1").reshape(len(packed), -1)
            payload = storage.tobytes()
        else:
            payload = packed.tobytes()
        if index in writes:
            view = views[writes[index]]
            start = view["byteOffset"]
            if out[start:start + view["byteLength"]] != payload or view["target"] != target:
                raise ValueError("共享 Draco accessor 数据不一致 / Conflicting shared Draco accessor")
            return
        view_id = append_view(payload, target)
        if stride != width * dtype.itemsize:
            views[view_id]["byteStride"] = stride
        if "bufferView" in acc:
            removed_views.add(acc["bufferView"])
        acc["bufferView"] = writes[index] = view_id
        acc.pop("byteOffset", None)
        for key in ("min", "max"):
            if key in acc:
                acc[key] = getattr(packed, key)(axis=0).tolist()

    extensions_removed = set()
    mesh_count = image_count = 0
    for mesh in doc.get("meshes", []):
        for primitive in mesh["primitives"]:
            extensions = primitive.get("extensions", {})
            if DRACO not in extensions:
                continue
            import DracoPy
            import numpy as np

            ext = extensions.pop(DRACO)
            if primitive.get("mode", 4) != 4 or "indices" not in primitive:
                raise ValueError("仅支持有索引的 Draco 三角网格 / Only indexed Draco triangles are supported")
            decoded = DracoPy.decode(read_view(ext["bufferView"]))
            faces = getattr(decoded, "faces", None)
            if faces is None or not faces.size or faces.max() >= len(decoded.points):
                raise ValueError("Draco 三角网格索引无效 / Invalid Draco triangle indices")
            write_accessor(primitive["indices"], faces.reshape(-1, 1), 34963)
            for semantic, attr_id in ext["attributes"].items():
                values = decoded.get_attribute_by_unique_id(attr_id)
                if values is None or len(values["data"]) != len(decoded.points):
                    raise ValueError("Draco 顶点属性无效 / Invalid Draco vertex attribute")
                write_accessor(primitive["attributes"][semantic], values["data"], 34962)
            if not extensions:
                primitive.pop("extensions")
            extensions_removed.add(DRACO)
            removed_views.add(ext["bufferView"])
            mesh_count += 1

    for image in images:
        if image.get("mimeType") != "image/webp":
            continue
        from PIL import Image

        index = image["bufferView"]
        with Image.open(io.BytesIO(read_view(index)), formats=("WEBP",)) as source:
            if source.width * source.height > 64_000_000:
                raise ValueError("贴图尺寸超限 / Texture dimensions exceed limit")
            stream = io.BytesIO()
            source.save(stream, "PNG")
        removed_views.add(index)
        image.update(bufferView=append_view(stream.getvalue()), mimeType="image/png")
        image_count += 1
    for texture in doc.get("textures", []):
        extensions = texture.get("extensions", {})
        if WEBP in extensions:
            image_id = extensions.pop(WEBP)["source"]
            if images[image_id].get("mimeType") != "image/png":
                raise ValueError("WebP 贴图引用无效 / Invalid WebP texture reference")
            texture["source"] = image_id
            if not extensions:
                texture.pop("extensions")
            extensions_removed.add(WEBP)

    if (used & {DRACO, WEBP}) - extensions_removed:
        raise ValueError("无法转换已声明的压缩扩展 / Could not convert declared compression extension")
    stats = {"draco_primitives": mesh_count, "webp_textures": image_count}
    if not mesh_count and not image_count:
        return data, stats
    for key in ("extensionsUsed", "extensionsRequired"):
        remaining = [item for item in doc.get(key, []) if item not in extensions_removed]
        if remaining:
            doc[key] = remaining
        else:
            doc.pop(key, None)

    # Keep original view indices for unrelated extensions. Reclaim unused source bytes
    # only when the remaining document uses core glTF view references exclusively.
    if not (used - extensions_removed):
        active = {a["bufferView"] for a in accessors + images if "bufferView" in a}
        for accessor in accessors:
            if "sparse" in accessor:
                active.update(accessor["sparse"][k]["bufferView"] for k in ("indices", "values"))
        drop = removed_views - active
        remap = {old: new for new, old in enumerate(i for i in range(len(views)) if i not in drop)}
        compact = bytearray()
        for old in remap:
            view = views[old]
            start = view.get("byteOffset", 0)
            compact.extend(b"\0" * (-len(compact) % 4))
            view["byteOffset"] = len(compact)
            compact.extend(out[start:start + view["byteLength"]])
        for item in accessors + images:
            if "bufferView" in item:
                item["bufferView"] = remap[item["bufferView"]]
        for accessor in accessors:
            if "sparse" in accessor:
                for key in ("indices", "values"):
                    item = accessor["sparse"][key]
                    item["bufferView"] = remap[item["bufferView"]]
        doc["bufferViews"] = [views[old] for old in remap]
        out = compact
    doc["buffers"] = [{"byteLength": len(out)}]
    out.extend(b"\0" * (-len(out) % 4))
    payload = json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    payload += b" " * (-len(payload) % 4)
    result = (
        struct.pack("<4sIII4s", b"glTF", 2, 28 + len(payload) + len(out), len(payload), b"JSON")
        + payload + struct.pack("<I4s", len(out), b"BIN\0") + out
    )
    return result, stats
