// These functions run in the extension's isolated world in the selected tab.
export function findLoadedInDocument() {
  return performance.getEntriesByType("resource").map(entry => entry.name).filter(name => {
    try {
      const url = new URL(name);
      return /^https?:$/u.test(url.protocol) && !url.username && !url.password && /\.glb$/iu.test(url.pathname);
    } catch {
      return false;
    }
  }).slice(0, 250);
}

export async function readLoadedInDocument(url, maxBytes) {
  // Do not use this as a general fetch proxy. Only re-read a GLB URL already
  // recorded by this document, with normal origin/CORS rules and no redirects.
  const address = new URL(url);
  if (!/^https?:$/u.test(address.protocol) || address.username || address.password
      || !/\.glb$/iu.test(address.pathname)
      || !performance.getEntriesByName(url, "resource").length) throw new Error("not recorded");
  const response = await fetch(url, {
    credentials: "same-origin", redirect: "error", signal: AbortSignal.timeout(20_000),
  });
  if (response.status !== 200 || !response.body || Number(response.headers.get("content-length")) > maxBytes) {
    await response.body?.cancel();
    throw new Error("response unavailable");
  }
  const chunks = [];
  let size = 0;
  const reader = response.body.getReader();
  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    size += value.length;
    if (size > maxBytes) {
      await reader.cancel();
      throw new Error("limit exceeded");
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  if (typeof bytes.toBase64 === "function") return bytes.toBase64();
  let binary = "";
  for (let i = 0; i < size; i += 16384) binary += String.fromCharCode(...bytes.subarray(i, i + 16384));
  return btoa(binary);
}
