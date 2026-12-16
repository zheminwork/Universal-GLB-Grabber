export const MAX_BYTES = 32 * 1024 * 1024;

export function isCandidate(response, resourceType) {
  const url = new URL(response.url);
  if (!["http:", "https:"].includes(url.protocol) || response.status !== 200) return false;
  const mime = (response.mimeType || "").split(";")[0].trim().toLowerCase();
  return url.pathname.toLowerCase().endsWith(".glb")
    || ["model/gltf-binary", "application/gltf-binary"].includes(mime)
    || (["XHR", "Fetch", "Other"].includes(resourceType)
      && ["", "application/octet-stream", "binary/octet-stream", "application/binary"].includes(mime));
}

export function verifyGlb(bytes) {
  if (bytes.length < 24 || bytes.length > MAX_BYTES) return false;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (view.getUint32(0, true) !== 0x46546c67 || view.getUint32(4, true) !== 2
      || view.getUint32(8, true) !== bytes.length) return false;
  const jsonLength = view.getUint32(12, true);
  if (!jsonLength || jsonLength % 4 || jsonLength > bytes.length - 20
      || view.getUint32(16, true) !== 0x4e4f534a) return false;
  try {
    const doc = JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(bytes.subarray(20, 20 + jsonLength)));
    if (doc?.asset?.version !== "2.0") return false;
  } catch {
    return false;
  }
  for (let i = 20 + jsonLength; i < bytes.length;) {
    if (i + 8 > bytes.length) return false;
    const size = view.getUint32(i, true);
    if (size % 4 || size > bytes.length - i - 8) return false;
    i += size + 8;
  }
  return true;
}

export function filename(title, url) {
  const leaf = new URL(url).pathname.split("/").pop();
  let name = title || leaf || "model";
  name = name.replace(/\.glb$/iu, "").replace(/[<>:"/\\|?*\u0000-\u001f]/gu, "_")
    .trim().slice(0, 100).replace(/^[. ]+|[. ]+$/gu, "");
  if (/^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/iu.test(name)) name = "_" + name;
  return (name || "model") + ".glb";
}
