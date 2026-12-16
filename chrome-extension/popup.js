const messages = {
  idle: "点击开始，再打开网页上的 3D 预览。 / Start capture, then open the page’s 3D preview.",
  capturing: "正在捕获。请点击网页的 3D 预览。 / Capturing. Open the page’s 3D preview.",
  saving: "正在保存 GLB… / Saving GLB…",
  complete: "已保存到 Chrome 下载。 / Saved to Chrome Downloads.",
  timeout: "60 秒内未捕获完整 GLB。可重新开始。 / No complete GLB in 60 seconds. Try again.",
  stopped: "捕获已停止。 / Capture stopped.",
  navigated: "页面已跳转，请在新页面重新开始。 / Page navigated. Restart capture on the new page.",
  unsupported: "请在 HTTP 或 HTTPS 网页使用。 / Open an HTTP or HTTPS page.",
  attachError: "无法监听此网页。请关闭该标签页的开发者工具后重试。 / Could not attach. Close DevTools for this tab and retry.",
  loadedError: "无法读取这个模型。资源可能已失效，或跨域限制阻止读取。 / Could not read this model. The URL may have expired or CORS may block it.",
  downloadError: "未能保存文件，请检查 Chrome 下载。 / Save failed. Check Chrome Downloads."
};
const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
const key = "status:" + tab?.id;
const start = document.querySelector("#start");
const stop = document.querySelector("#stop");
const text = document.querySelector("#status");
const loaded = document.querySelector("#loaded");
const results = document.querySelector("#results");
const list = document.querySelector("#list");
let current = "idle";
let busy = false;

function controls() {
  const inactive = busy || ["capturing", "saving", "unsupported"].includes(current);
  start.disabled = loaded.disabled = inactive;
  for (const button of list.querySelectorAll("button")) button.disabled = inactive;
  stop.hidden = current !== "capturing";
}

function show(value = {}) {
  current = value.state || "idle";
  text.textContent = messages[current] + (current === "complete" && value.name ? " " + value.name : "");
  controls();
}

async function send(action) {
  busy = stop.disabled = true;
  controls();
  try {
    if (!await chrome.runtime.sendMessage({action, tabId: tab.id})) show({state: "attachError"});
  } catch {
    show({state: "attachError"});
  } finally {
    busy = stop.disabled = false;
    controls();
  }
}

async function scanLoaded() {
  busy = true;
  results.hidden = false;
  results.textContent = "正在查找… / Looking for models…";
  list.replaceChildren();
  controls();
  try {
    const response = await chrome.runtime.sendMessage({action: "findLoaded", tabId: tab.id});
    if (!response?.ok) throw new Error("Scan failed");
    const {items, token} = response;
    results.textContent = items.length
      ? `找到 ${items.length} 个 GLB，点击文件名下载 / ${items.length} GLBs found; click a filename to download.`
      : "未找到可列出的 GLB。可尝试「开始捕获」。 / No GLB in the resource list. Try Start capture.";
    for (const {label, index} of items) {
      const button = document.createElement("button");
      button.textContent = label;
      button.onclick = async () => {
        busy = true;
        controls();
        try {
          if (!(await chrome.runtime.sendMessage({action: "downloadLoaded", tabId: tab.id, token, index}))?.ok) {
            show({state: "loadedError"});
          }
        } catch {
          show({state: "loadedError"});
        } finally {
          busy = false;
          controls();
        }
      };
      list.append(button);
    }
  } catch {
    results.textContent = "无法读取当前页的资源记录。 / Could not read this page’s resource history.";
  } finally {
    busy = false;
    controls();
  }
}

if (Number.isInteger(tab?.id) && /^https?:\/\//u.test(tab.url || "")) {
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "session" && changes[key]) show(changes[key].newValue);
  });
  show((await chrome.storage.session.get(key))[key]);
  start.onclick = () => send("start");
  stop.onclick = () => send("stop");
  loaded.onclick = scanLoaded;
} else {
  show({state: "unsupported"});
}
