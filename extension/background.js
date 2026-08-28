/**
 * Web Control Recorder - Background Service Worker
 *
 * Tracks backend recording state and forwards structured browser actions.
 * Screenshots are captured only on explicit fallback requests.
 */

const API = "http://127.0.0.1:8000";

let isRecording = false;
let backendReachable = true;

async function pollStatus() {
  try {
    const res = await fetch(`${API}/api/train/status`, { signal: AbortSignal.timeout(3000) });
    if (!res.ok) throw new Error(`status ${res.status}`);
    const data = await res.json();
    const wasRecording = isRecording;
    isRecording = data.recording === true;
    backendReachable = true;

    if (isRecording) {
      chrome.action.setBadgeText({ text: "REC" });
      chrome.action.setBadgeBackgroundColor({ color: "#dc2626" });
    } else {
      chrome.action.setBadgeText({ text: "" });
    }

    if (wasRecording !== isRecording) {
      chrome.runtime.sendMessage({ type: "status_update", recording: isRecording }).catch(() => {});
      if (wasRecording && !isRecording) flushAllTabs();
    }
  } catch {
    const wasReachable = backendReachable;
    const wasRecording = isRecording;
    backendReachable = false;
    isRecording = false;

    chrome.action.setBadgeText({ text: "OFF" });
    chrome.action.setBadgeBackgroundColor({ color: "#6b7280" });

    if (wasReachable) {
      chrome.runtime.sendMessage({ type: "status_update", recording: false }).catch(() => {});
      if (wasRecording) {
        chrome.notifications.create({
          type: "basic",
          iconUrl: "icons/icon128.png",
          title: "Web Control stopped responding",
          message: "Your last few steps may not have been saved. Open Web Control to keep recording.",
        });
      }
    }
  }
}

function flushAllTabs() {
  chrome.tabs.query({}, (tabs) => {
    for (const tab of tabs) {
      if (tab.id) chrome.tabs.sendMessage(tab.id, { type: "flush_fills" }).catch(() => {});
    }
  });
}

pollStatus();
setInterval(pollStatus, 2000);

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type === "action" && sender.tab) {
    handleAction(msg.data, sender.tab)
      .then((result) => sendResponse(result))
      .catch((error) => sendResponse({ ok: false, error: String(error && error.message ? error.message : error) }));
    return true;
  }

  if (msg.type === "capture_fallback_screenshot" && sender.tab) {
    captureFallbackScreenshot(msg.data || {}, sender.tab)
      .then((result) => sendResponse(result))
      .catch((error) => sendResponse({ ok: false, error: String(error && error.message ? error.message : error) }));
    return true;
  }

  if (msg.type === "capture_checkpoint" && sender.tab) {
    captureCheckpoint(msg.data || {}, sender.tab)
      .then((result) => sendResponse(result))
      .catch((error) => sendResponse({ ok: false, error: String(error && error.message ? error.message : error) }));
    return true;
  }

  if (msg.type === "get_status") {
    sendResponse({ recording: isRecording });
    return false;
  }

  return false;
});

async function refreshRecordingState() {
  if (isRecording) return true;
  try {
    const res = await fetch(`${API}/api/train/status`, { signal: AbortSignal.timeout(2000) });
    if (res.ok) {
      const data = await res.json();
      isRecording = data.recording === true;
    }
  } catch {
    // Backend may be offline.
  }
  return isRecording;
}

async function handleAction(eventData, tab) {
  if (!(await refreshRecordingState())) return { ok: false, ignored: true, reason: "not_recording" };

  const pageUrl = eventData.url || tab.url || "";
  if (isLocalUrl(pageUrl)) return { ok: false, ignored: true, reason: "local_page" };

  const payload = {
    id: eventData.id || `a-${Date.now()}`,
    timestamp: eventData.timestamp || Date.now(),
    url: pageUrl,
    action: eventData.action || eventData.type || "unknown",
    type: eventData.type || eventData.action || "unknown",
    selector: eventData.selector || "",
    selectorType: eventData.selectorType || "",
    selectorAlternates: Array.isArray(eventData.selectorAlternates) ? eventData.selectorAlternates : [],
    selectorFailed: Boolean(eventData.selectorFailed),
    selectorConfidence: eventData.selectorConfidence || "weak",
    mergeWithPrevious: Boolean(eventData.mergeWithPrevious),
    text: eventData.text || "",
    label: eventData.label || "",
    tag: eventData.tag || "",
    role: eventData.role || "",
    framePath: Array.isArray(eventData.framePath) ? eventData.framePath : [],
    value: eventData.value || "",
    valueMode: eventData.valueMode || "",
    checked: typeof eventData.checked === "boolean" ? eventData.checked : null,
    sensitive: Boolean(eventData.sensitive),
    metadata: eventData.metadata || {},
    screenshot: eventData.screenshot || "",
    screenshotReason: eventData.screenshotReason || "",
  };

  await fetch(`${API}/api/train/action`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(10000),
  });

  return { ok: true };
}

async function captureFallbackScreenshot(data, tab) {
  if (!(await refreshRecordingState())) return { ok: false, ignored: true, reason: "not_recording" };

  let screenshotDataUrl = "";
  try {
    screenshotDataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "png", quality: 85 });
  } catch (error) {
    return { ok: false, error: String(error && error.message ? error.message : error) };
  }

  const screenshot = screenshotDataUrl ? screenshotDataUrl.split(",")[1] || "" : "";
  const payload = {
    id: data.id || `fallback-${Date.now()}`,
    timestamp: Date.now(),
    url: data.url || tab.url || "",
    action: "screenshot",
    type: "screenshot",
    selector: data.selector || "",
    selectorType: data.selectorType || "",
    selectorAlternates: [],
    selectorFailed: true,
    text: data.text || "",
    label: data.label || "Fallback screenshot",
    tag: "",
    role: "",
    framePath: [],
    value: "",
    checked: null,
    sensitive: false,
    metadata: data.metadata || {},
    screenshot,
    screenshotReason: data.reason || "explicit_fallback",
  };

  await fetch(`${API}/api/train/action`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(10000),
  });

  return { ok: true, screenshotCaptured: Boolean(screenshot) };
}

async function captureCheckpoint(data, tab) {
  if (!(await refreshRecordingState())) return { ok: false, ignored: true, reason: "not_recording" };
  if (!data.actionId || !data.region) return { ok: false, error: "Missing actionId or region" };

  let screenshotDataUrl = "";
  try {
    screenshotDataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "png" });
  } catch (error) {
    return { ok: false, error: String(error && error.message ? error.message : error) };
  }

  let referenceImage = "";
  try {
    referenceImage = await cropDataUrlToPct(screenshotDataUrl, data.region);
  } catch (error) {
    return { ok: false, error: "Failed to crop checkpoint image: " + String(error && error.message ? error.message : error) };
  }
  if (!referenceImage || referenceImage.length < 100) {
    return { ok: false, error: "Captured checkpoint image was empty — try selecting a larger region" };
  }

  try {
    const res = await fetch(`${API}/api/train/checkpoint`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actionId: data.actionId, region: data.region, referenceImage }),
      signal: AbortSignal.timeout(10000),
    });
    if (!res.ok) return { ok: false, error: "Backend rejected checkpoint (status " + res.status + ")" };
  } catch (error) {
    return { ok: false, error: String(error && error.message ? error.message : error) };
  }

  return { ok: true };
}

function dataUrlToBlob(dataUrl) {
  const [header, base64] = dataUrl.split(",");
  const mimeMatch = header.match(/data:(.*);base64/);
  const mime = mimeMatch ? mimeMatch[1] : "image/png";
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type: mime });
}

function arrayBufferToBase64(buffer) {
  let binary = "";
  const bytes = new Uint8Array(buffer);
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
  return btoa(binary);
}

async function cropDataUrlToPct(dataUrl, region) {
  const blob = dataUrlToBlob(dataUrl);
  const bitmap = await createImageBitmap(blob);
  const width = bitmap.width;
  const height = bitmap.height;
  const x = Math.max(0, Math.round(width * ((region.xPct || 0) / 100)));
  const y = Math.max(0, Math.round(height * ((region.yPct || 0) / 100)));
  const w = Math.max(1, Math.round(width * ((region.wPct || 100) / 100)));
  const h = Math.max(1, Math.round(height * ((region.hPct || 100) / 100)));
  const canvas = new OffscreenCanvas(w, h);
  const ctx = canvas.getContext("2d");
  ctx.drawImage(bitmap, x, y, w, h, 0, 0, w, h);
  const croppedBlob = await canvas.convertToBlob({ type: "image/png" });
  const buffer = await croppedBlob.arrayBuffer();
  return arrayBufferToBase64(buffer);
}

function isLocalUrl(url) {
  try {
    const host = new URL(url).hostname;
    return host === "localhost" || host === "127.0.0.1" || host === "0.0.0.0";
  } catch {
    return false;
  }
}
