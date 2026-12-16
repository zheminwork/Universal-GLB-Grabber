import {MAX_BYTES} from "./glb.mjs";

const active = new Set();
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message.target !== "offscreen" || sender.id !== chrome.runtime.id
      || sender.url !== chrome.runtime.getURL("background.js")) return false;
  if (message.revoke && active.delete(message.revoke)) URL.revokeObjectURL(message.revoke);
  if (typeof message.base64 === "string" && message.base64.length <= Math.ceil(MAX_BYTES / 3) * 4) {
    const bytes = Uint8Array.from(atob(message.base64), char => char.charCodeAt(0));
    const url = URL.createObjectURL(new Blob([bytes], {type: "model/gltf-binary"}));
    active.add(url);
    reply({url});
  } else {
    reply({});
  }
  return false;
});
