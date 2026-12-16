import {MAX_BYTES, filename, isCandidate, verifyGlb} from "./glb.mjs";
import {findLoadedInDocument, readLoadedInDocument} from "./loaded.js";

const sessions = new Map();
const downloads = new Map();
const reading = new Set();
const OFFSCREEN = "download.html";
const key = tabId => "status:" + tabId;
const selectionKey = tabId => "loaded:" + tabId;
let creating;

async function status(tabId, state, extra = {}) {
  await chrome.storage.session.set({[key(tabId)]: {state, ...extra}});
}

async function end(tabId, session) {
  if (sessions.get(tabId) !== session || session.ending) return false;
  session.ending = true;
  clearTimeout(session.timer);
  await chrome.debugger.detach({tabId}).catch(() => {});
  await chrome.action.setBadgeText({tabId, text: ""}).catch(() => {});
  sessions.delete(tabId);
  return true;
}

async function reason(tabId, session, state) {
  if (await end(tabId, session)) await status(tabId, state);
}

async function start(tabId) {
  if (sessions.has(tabId) || reading.has(tabId)) return;
  const tab = await chrome.tabs.get(tabId);
  if (!/^https?:\/\//u.test(tab.url || "")) throw new Error("unsupported");
  if (sessions.has(tabId) || reading.has(tabId)) return;
  const session = {title: tab.title, pending: new Map(), probes: 0};
  sessions.set(tabId, session);
  try {
    await chrome.debugger.attach({tabId}, "1.3");
  } catch {
    sessions.delete(tabId);
    throw new Error("attach");
  }
  try {
    await chrome.debugger.sendCommand({tabId}, "Page.enable");
    await chrome.debugger.sendCommand({tabId}, "Network.enable", {
      maxResourceBufferSize: MAX_BYTES,
      maxTotalBufferSize: 2 * MAX_BYTES
    });
    session.timer = setTimeout(() => void reason(tabId, session, "timeout"), 60_000);
    await chrome.action.setBadgeText({tabId, text: "REC"});
    await status(tabId, "capturing");
  } catch {
    await end(tabId, session);
    throw new Error("attach");
  }
}

async function offscreen() {
  if (!creating) {
    creating = (async () => {
      if (await chrome.offscreen.hasDocument()) return;
      await chrome.offscreen.createDocument({
        url: OFFSCREEN, reasons: ["BLOBS"],
        justification: "Save verified GLB bytes locally without replaying the page request."
      });
    })().finally(() => { creating = undefined; });
  }
  await creating;
}

async function save(tabId, session, url, base64, size) {
  if (sessions.get(tabId) !== session || session.saving) return;
  session.saving = true;
  clearTimeout(session.timer);
  try {
    await status(tabId, "saving");
    const name = filename(session.title, url);
    await queueDownload(tabId, name, base64, size, () => end(tabId, session));
  } catch {
    await end(tabId, session);
    if (!sessions.has(tabId) && await chrome.tabs.get(tabId).catch(() => null)) await status(tabId, "downloadError");
  }
}

async function queueDownload(tabId, name, base64, size, cleanup = async () => {}) {
  await offscreen();
  const blob = (await chrome.runtime.sendMessage({target: "offscreen", base64}))?.url;
  if (!blob) throw new Error("No blob URL");
  try {
    const id = await chrome.downloads.download({url: blob, filename: name, conflictAction: "uniquify"});
    await cleanup();
    downloads.set(id, {tabId, blob, name, size});
    const [item] = await chrome.downloads.search({id});
    await updateDownload(id, item?.state);
  } catch (error) {
    await revoke(blob);
    throw error;
  }
}

async function findLoaded(tabId) {
  const tab = await chrome.tabs.get(tabId);
  if (!/^https?:\/\//u.test(tab.url || "")) throw new Error("unsupported");
  const [frame] = await chrome.scripting.executeScript({target: {tabId}, func: findLoadedInDocument});
  if (!frame?.documentId) throw new Error("No document");
  const items = [...new Set(frame.result)].map(url => {
    const leaf = new URL(url).pathname.split("/").pop();
    let label = leaf;
    try { label = decodeURIComponent(leaf); } catch { /* malformed escape */ }
    return {url, label, name: filename(label, url)};
  }).sort((a, b) => a.label.localeCompare(b.label, undefined, {numeric: true}));
  const token = crypto.randomUUID();
  await chrome.storage.session.set({[selectionKey(tabId)]: {token, documentId: frame.documentId, items}});
  return {ok: true, token, items: items.map(({label}, index) => ({label, index}))};
}

async function downloadLoaded(tabId, message) {
  if (!Number.isInteger(message.index) || message.index < 0) return {ok: false};
  const slot = selectionKey(tabId);
  const selection = (await chrome.storage.session.get(slot))[slot];
  const item = selection?.items[message.index];
  if (!item || selection.token !== message.token || reading.has(tabId) || sessions.has(tabId)) return {ok: false};
  reading.add(tabId);
  try {
    await status(tabId, "saving");
    const [frame] = await chrome.scripting.executeScript({
      target: {tabId, documentIds: [selection.documentId]}, func: readLoadedInDocument, args: [item.url, MAX_BYTES],
    });
    const base64 = frame?.result;
    if (typeof base64 !== "string" || base64.length > Math.ceil(MAX_BYTES / 3) * 4) throw new Error("Invalid result");
    const bytes = Uint8Array.from(atob(base64), char => char.charCodeAt(0));
    if (!verifyGlb(bytes)) throw new Error("Invalid GLB");
    await queueDownload(tabId, item.name, base64, bytes.length);
    return {ok: true};
  } catch {
    if (await chrome.tabs.get(tabId).catch(() => null)) await status(tabId, "loadedError");
    return {ok: false};
  } finally {
    reading.delete(tabId);
  }
}

function revoke(url) {
  return chrome.runtime.sendMessage({target: "offscreen", revoke: url}).catch(() => {});
}

async function updateDownload(id, state) {
  const entry = downloads.get(id);
  if (!entry || !["complete", "interrupted"].includes(state)) return;
  downloads.delete(id);
  await revoke(entry.blob);
  if (!sessions.has(entry.tabId) && await chrome.tabs.get(entry.tabId).catch(() => null)) {
    await status(entry.tabId, state === "complete" ? "complete" : "downloadError", {name: entry.name, size: entry.size});
  }
}

chrome.downloads.onChanged.addListener(delta => void updateDownload(delta.id, delta.state?.current));

chrome.debugger.onEvent.addListener(async ({tabId}, method, params) => {
  const session = sessions.get(tabId);
  if (!session || session.saving || session.ending) return;
  try {
    if (method === "Page.frameNavigated" && !params.frame.parentId) {
      await reason(tabId, session, "navigated");
    } else if (method === "Network.responseReceived" && isCandidate(params.response, params.type)) {
      if (session.pending.size < 128) session.pending.set(params.requestId, params.response.url);
    } else if (method === "Network.loadingFailed") {
      session.pending.delete(params.requestId);
    } else if (method === "Network.loadingFinished") {
      const url = session.pending.get(params.requestId);
      session.pending.delete(params.requestId);
      if (!url || params.encodedDataLength > MAX_BYTES + 65536 || session.probes >= 100) return;
      session.probes++;
      const response = await chrome.debugger.sendCommand({tabId}, "Network.getResponseBody", {requestId: params.requestId});
      if (!response.base64Encoded || response.body.length > Math.ceil(MAX_BYTES / 3) * 4) return;
      const bytes = Uint8Array.from(atob(response.body), char => char.charCodeAt(0));
      if (verifyGlb(bytes)) await save(tabId, session, url, response.body, bytes.length);
    }
  } catch {
    // Cached or evicted responses can be unavailable. Keep listening for a complete GLB.
  }
});

chrome.debugger.onDetach.addListener(({tabId}, detail) => {
  const session = sessions.get(tabId);
  if (!session || session.ending) return;
  sessions.delete(tabId);
  clearTimeout(session.timer);
  void chrome.action.setBadgeText({tabId, text: ""}).catch(() => {});
  if (detail !== "target_closed" && !session.saving) void status(tabId, "stopped");
});

chrome.tabs.onRemoved.addListener(tabId => {
  const session = sessions.get(tabId);
  if (session) {
    clearTimeout(session.timer);
    sessions.delete(tabId);
  }
  void chrome.storage.session.remove([key(tabId), selectionKey(tabId)]);
});

chrome.tabs.onUpdated.addListener((tabId, changes) => {
  if (changes.status === "loading") void chrome.storage.session.remove(selectionKey(tabId));
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!["start", "stop", "findLoaded", "downloadLoaded"].includes(message.action) || sender.url !== chrome.runtime.getURL("popup.html")
      || !Number.isInteger(message.tabId)) return false;
  (async () => {
    const tabId = message.tabId;
    if (message.action === "findLoaded") {
      sendResponse(await findLoaded(tabId).catch(() => ({ok: false})));
      return;
    }
    if (message.action === "downloadLoaded") {
      sendResponse(await downloadLoaded(tabId, message));
      return;
    }
    if (message.action === "start") {
      try {
        await start(tabId);
      } catch (error) {
        await status(tabId, error.message === "unsupported" ? "unsupported" : "attachError");
      }
    } else {
      const session = sessions.get(tabId);
      if (session && !session.saving) await reason(tabId, session, "stopped");
    }
    sendResponse(true);
  })().catch(() => sendResponse(false));
  return true;
});
