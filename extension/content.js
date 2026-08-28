/**
 * Web Control Recorder - Content Script
 *
 * Records browser actions as structured JSON. Screenshots are not captured here
 * and are only requested by the background worker for explicit fallback cases.
 */

(function () {
  "use strict";

  if (window.__wcActionRecorderInjected) return;
  window.__wcActionRecorderInjected = true;

  const IGNORED_HOSTS = new Set(["localhost", "127.0.0.1", "0.0.0.0"]);
  const TEST_ATTRS = ["data-testid", "data-test", "data-cy", "data-qa"];
  const generatedClassRe = /(^|\b)(css-|sc-|chakra-|Mui|ant-|_ng|ng-|jsx-|emotion-|__)|[a-f0-9]{6,}|^\d/;
  const fillDebounce = new Map();
  const fieldValueSnapshot = new WeakMap();
  let lastUrl = location.href;
  let sequence = 0;
  let lastActionId = "";
  let isRecording = false;

  function shouldRecordPage() {
    const host = (location.hostname || "").toLowerCase();
    return !IGNORED_HOSTS.has(host) && !host.endsWith(".local");
  }

  const FRAME_PATH = computeFramePath();
  if (FRAME_PATH === null) return;
  const IS_TOP_FRAME = window === window.top;

  function cssEscape(value) {
    if (window.CSS && typeof window.CSS.escape === "function") return window.CSS.escape(value);
    return String(value).replace(/["\\#.:,[\]()=>+~*^$|]/g, "\\$&");
  }

  function quoteAttr(value) {
    return String(value).replace(/\\/g, "\\\\").replace(/"/g, '\\"');
  }

  function isUniqueSelector(selector, doc) {
    try {
      return (doc || document).querySelectorAll(selector).length === 1;
    } catch {
      return false;
    }
  }

  function firstUnique(candidates, doc) {
    for (const candidate of candidates) {
      if (candidate.selector && isUniqueSelector(candidate.selector, doc)) return candidate;
    }
    return null;
  }

  function stableClasses(el) {
    const raw = String(el.getAttribute("class") || "").trim();
    if (!raw) return [];
    return raw
      .split(/\s+/)
      .filter((name) => name && name.length <= 40 && !generatedClassRe.test(name))
      .slice(0, 3);
  }

  function nthOfType(el) {
    let index = 1;
    let sibling = el.previousElementSibling;
    while (sibling) {
      if (sibling.tagName === el.tagName) index += 1;
      sibling = sibling.previousElementSibling;
    }
    return index;
  }

  function cssPath(el, doc) {
    const ownerDoc = doc || document;
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && node !== ownerDoc.body && parts.length < 5) {
      const tag = node.tagName.toLowerCase();
      const classes = stableClasses(node);
      let part = tag;
      if (classes.length) part += "." + classes.map(cssEscape).join(".");

      const name = node.getAttribute("name");
      const type = node.getAttribute("type");
      if (name) part += `[name="${quoteAttr(name)}"]`;
      else if (type && tag === "input") part += `[type="${quoteAttr(type)}"]`;

      const selector = [part, ...parts].join(" > ");
      if (isUniqueSelector(selector, ownerDoc)) return selector;

      part += `:nth-of-type(${nthOfType(node)})`;
      parts.unshift(part);
      node = node.parentElement;
    }
    if (parts.length) {
      const selector = parts.join(" > ");
      if (isUniqueSelector(selector, ownerDoc)) return selector;
      return selector;
    }
    return el.tagName ? el.tagName.toLowerCase() : "";
  }

  function xpathLiteral(value) {
    if (!value.includes('"')) return `"${value}"`;
    if (!value.includes("'")) return `'${value}'`;
    return "concat(" + value.split('"').map((part) => `"${part}"`).join(', \'"\', ') + ")";
  }

  function xpathFor(el) {
    const text = visibleText(el);
    const tag = el.tagName ? el.tagName.toLowerCase() : "*";
    if (text && text.length <= 80) {
      return `//${tag}[normalize-space()=${xpathLiteral(text)}]`;
    }
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1) {
      const nodeTag = node.tagName.toLowerCase();
      parts.unshift(`${nodeTag}[${nthOfType(node)}]`);
      node = node.parentElement;
    }
    return "/" + parts.join("/");
  }

  function visibleText(el) {
    return String(el.innerText || el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 120);
  }

  function labelText(el) {
    if (!el) return "";
    const id = el.getAttribute("id");
    if (id) {
      const label = document.querySelector(`label[for="${cssEscape(id)}"]`);
      if (label) return visibleText(label);
    }
    const wrappingLabel = el.closest("label");
    if (wrappingLabel) return visibleText(wrappingLabel);
    return "";
  }

  function elementLabel(el) {
    return (
      el.getAttribute("aria-label") ||
      labelText(el) ||
      el.getAttribute("placeholder") ||
      el.getAttribute("name") ||
      el.getAttribute("title") ||
      el.getAttribute("alt") ||
      visibleText(el)
    ).slice(0, 120);
  }

  function buildSelector(el, doc) {
    const ownerDoc = doc || document;
    if (!el || el.nodeType !== 1) {
      return {
        selector: "",
        selectorType: "failed",
        selectorAlternates: [],
        selectorFailed: true,
      };
    }

    const tag = el.tagName.toLowerCase();
    const candidates = [];

    for (const attr of TEST_ATTRS) {
      const value = el.getAttribute(attr);
      if (value) candidates.push({ selector: `[${attr}="${quoteAttr(value)}"]`, selectorType: attr });
    }

    const id = el.getAttribute("id");
    if (id && !/^\d/.test(id)) candidates.push({ selector: `#${cssEscape(id)}`, selectorType: "id" });

    const name = el.getAttribute("name");
    if (name) candidates.push({ selector: `${tag}[name="${quoteAttr(name)}"]`, selectorType: "name" });

    const aria = el.getAttribute("aria-label");
    if (aria) candidates.push({ selector: `${tag}[aria-label="${quoteAttr(aria)}"]`, selectorType: "aria-label" });

    const primary = firstUnique(candidates, ownerDoc);
    const css = cssPath(el, ownerDoc);
    const xpath = "xpath=" + xpathFor(el);
    const alternates = candidates.map((c) => c.selector);
    if (css && !alternates.includes(css)) alternates.push(css);
    alternates.push(xpath);

    if (primary) {
      return {
        selector: primary.selector,
        selectorType: primary.selectorType,
        selectorAlternates: alternates.filter((s) => s !== primary.selector),
        selectorFailed: false,
        selectorConfidence: "strong",
      };
    }

    if (css) {
      return {
        selector: css,
        selectorType: isUniqueSelector(css, ownerDoc) ? "css" : "css-path",
        selectorAlternates: alternates.filter((s) => s !== css),
        selectorFailed: !isUniqueSelector(css, ownerDoc),
        selectorConfidence: "weak",
      };
    }

    return {
      selector: xpath,
      selectorType: "xpath",
      selectorAlternates: [],
      selectorFailed: false,
      selectorConfidence: "weak",
    };
  }

  function computeFramePath() {
    const path = [];
    let win = window;
    while (win !== win.top) {
      let frameEl;
      let parentDoc;
      try {
        frameEl = win.frameElement;
        parentDoc = win.parent.document;
      } catch {
        return null;
      }
      if (!frameEl || !parentDoc) return null;
      const selector = buildSelector(frameEl, parentDoc).selector;
      if (!selector) return null;
      path.unshift(selector);
      win = win.parent;
    }
    return path;
  }

  function commonFields(action, el) {
    const selector = buildSelector(el);
    const rect = el && el.getBoundingClientRect ? el.getBoundingClientRect() : null;
    const inputType = el && el.getAttribute ? (el.getAttribute("type") || "").toLowerCase() : "";

    return {
      id: `a-${Date.now()}-${++sequence}`,
      timestamp: Date.now(),
      url: location.href,
      action,
      type: action,
      selector: selector.selector,
      selectorType: selector.selectorType,
      selectorAlternates: selector.selectorAlternates,
      selectorFailed: selector.selectorFailed,
      selectorConfidence: selector.selectorConfidence,
      text: el ? visibleText(el) : "",
      label: el ? elementLabel(el) : "",
      tag: el && el.tagName ? el.tagName.toLowerCase() : "",
      role: el && el.getAttribute ? (el.getAttribute("role") || "") : "",
      framePath: FRAME_PATH,
      value: "",
      checked: null,
      screenshot: null,
      screenshotReason: null,
      metadata: {
        name: el && el.getAttribute ? (el.getAttribute("name") || "") : "",
        ariaLabel: el && el.getAttribute ? (el.getAttribute("aria-label") || "") : "",
        inputHint: el && el.getAttribute ? (el.getAttribute("placeholder") || "") : "",
        inputType,
        rect: rect ? {
          x: Math.round(rect.x),
          y: Math.round(rect.y),
          width: Math.round(rect.width),
          height: Math.round(rect.height),
        } : null,
      },
    };
  }

  function sendAction(data) {
    if (!shouldRecordPage()) return;
    lastActionId = data.id || lastActionId;
    try {
      chrome.runtime.sendMessage({ type: "action", data });
    } catch {
      // Extension context can be invalidated during navigation.
    }
  }

  function sameLocationExceptHash(urlA, urlB) {
    try {
      const a = new URL(urlA);
      const b = new URL(urlB);
      return a.origin === b.origin && a.pathname === b.pathname && a.search === b.search;
    } catch {
      return false;
    }
  }

  function recordNavigation(reason, previousUrl) {
    if (!shouldRecordPage()) return;
    sendAction({
      id: `a-${Date.now()}-${++sequence}`,
      timestamp: Date.now(),
      url: location.href,
      action: "navigation",
      type: "navigation",
      selector: "",
      selectorType: "none",
      selectorAlternates: [],
      selectorFailed: false,
      selectorConfidence: "strong",
      mergeWithPrevious: Boolean(previousUrl) && sameLocationExceptHash(location.href, previousUrl),
      text: document.title || "",
      label: reason || "Page navigation",
      tag: "",
      role: "",
      framePath: FRAME_PATH,
      value: location.href,
      checked: null,
      screenshot: null,
      screenshotReason: null,
      metadata: { title: document.title || "", reason: reason || "" },
    });
  }

  function recordFill(el, force) {
    const tag = el.tagName;
    if (tag !== "INPUT" && tag !== "TEXTAREA") return;
    const type = (el.getAttribute("type") || "text").toLowerCase();
    if (["hidden", "checkbox", "radio", "submit", "button", "reset", "file"].includes(type)) return;

    fieldValueSnapshot.set(el, el.value);

    const action = commonFields("fill", el);
    if (type === "password") {
      action.value = "";
      action.valueMode = "ask_before_run";
      action.sensitive = true;
    } else {
      action.value = el.value || "";
      action.valueMode = "static";
      action.sensitive = false;
    }
    if (!force && !action.value && !action.sensitive) return;
    sendAction(action);
  }

  function scheduleFill(el) {
    const key = buildSelector(el).selector || elementLabel(el);
    if (fillDebounce.has(key)) clearTimeout(fillDebounce.get(key));
    fillDebounce.set(key, setTimeout(() => recordFill(el, false), 700));
  }

  // Widgets like calendar/date pickers and custom dropdowns set an input's
  // value via script, without dispatching a native input/change event. We'd
  // otherwise miss the resulting value entirely. After any click, diff every
  // field's value against its last known snapshot and synthesize a fill/select
  // action for whatever changed.
  function fieldKind(el) {
    if (!el || !el.tagName) return null;
    if (el.tagName === "SELECT") return "select";
    if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (["hidden", "checkbox", "radio", "submit", "button", "reset", "file", "password"].includes(type)) return null;
      return "fill";
    }
    return null;
  }

  function checkFieldForExternalChange(el) {
    const kind = fieldKind(el);
    if (!kind) return;
    if (el.closest("[data-wc-ignore]")) return;
    const value = el.value;
    if (!fieldValueSnapshot.has(el)) {
      fieldValueSnapshot.set(el, value);
      return;
    }
    if (fieldValueSnapshot.get(el) === value) return;
    fieldValueSnapshot.set(el, value);

    if (kind === "select") {
      const option = el.options[el.selectedIndex];
      const action = commonFields("select", el);
      action.value = el.value;
      action.text = option ? option.text : el.value;
      sendAction(action);
    } else {
      recordFill(el, true);
    }
  }

  function scanForExternalFieldChanges() {
    document.querySelectorAll("input, textarea, select").forEach(checkFieldForExternalChange);
  }

  let externalChangeScanTimer = null;
  function scheduleExternalChangeScan() {
    if (externalChangeScanTimer) clearTimeout(externalChangeScanTimer);
    externalChangeScanTimer = setTimeout(() => {
      externalChangeScanTimer = null;
      scanForExternalFieldChanges();
    }, 250);
  }

  document.addEventListener("click", (event) => {
    const el = event.target && event.target.nodeType === 1 ? event.target : event.target.parentElement;
    if (!el) return;
    if (el.closest("[data-wc-ignore]")) return;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) return;
    sendAction(commonFields("click", el));
    scheduleExternalChangeScan();
  }, true);

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey) return;
    const el = event.target;
    if (!el || el.nodeType !== 1) return;
    sendAction(commonFields("enter", el));
  }, true);

  document.addEventListener("input", (event) => {
    const el = event.target;
    if (!el || !el.tagName) return;
    if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") scheduleFill(el);
  }, true);

  document.addEventListener("focusout", (event) => {
    const el = event.target;
    if (!el || !el.tagName) return;
    const key = buildSelector(el).selector || elementLabel(el);
    if (fillDebounce.has(key)) clearTimeout(fillDebounce.get(key));
    recordFill(el, false);
  }, true);

  document.addEventListener("change", (event) => {
    const el = event.target;
    if (!el || !el.tagName) return;

    if (el.tagName === "SELECT") {
      fieldValueSnapshot.set(el, el.value);
      const option = el.options[el.selectedIndex];
      const action = commonFields("select", el);
      action.value = el.value;
      action.text = option ? option.text : el.value;
      sendAction(action);
      return;
    }

    if (el.tagName === "INPUT") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (type === "checkbox") {
        const action = commonFields("check", el);
        action.checked = Boolean(el.checked);
        action.value = el.value || "";
        sendAction(action);
      } else if (type === "radio") {
        const action = commonFields("radio", el);
        action.checked = Boolean(el.checked);
        action.value = el.value || "";
        sendAction(action);
      }
    }
  }, true);

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form || form.nodeType !== 1) return;
    sendAction(commonFields("submit", form));
  }, true);

  function checkNavigation(reason) {
    if (location.href !== lastUrl) {
      const previousUrl = lastUrl;
      lastUrl = location.href;
      recordNavigation(reason, previousUrl);
    }
  }

  if (IS_TOP_FRAME) {
    const originalPushState = history.pushState;
    const originalReplaceState = history.replaceState;
    history.pushState = function () {
      const result = originalPushState.apply(this, arguments);
      setTimeout(() => checkNavigation("history.pushState"), 0);
      return result;
    };
    history.replaceState = function () {
      const result = originalReplaceState.apply(this, arguments);
      setTimeout(() => checkNavigation("history.replaceState"), 0);
      return result;
    };
    window.addEventListener("popstate", () => checkNavigation("popstate"));
    window.addEventListener("hashchange", () => checkNavigation("hashchange"));
    window.addEventListener("load", () => {
      lastUrl = location.href;
      recordNavigation("page_load");
    });

    if (document.readyState === "complete" || document.readyState === "interactive") {
      recordNavigation("content_script_ready");
    }
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.type === "flush_fills") {
      document.querySelectorAll("input, textarea").forEach((el) => recordFill(el, true));
    }
    if (msg.type === "status_update") {
      setRecording(Boolean(msg.recording));
    }
  });

  // ── Checkpoint capture UI ──────────────────────────────────────────────
  let checkpointButton = null;

  function setRecording(recording) {
    isRecording = recording;
    if (!IS_TOP_FRAME) return;
    if (!shouldRecordPage()) return;
    if (isRecording) ensureCheckpointButton();
    else removeCheckpointButton();
  }

  function ensureCheckpointButton() {
    if (checkpointButton) return;
    checkpointButton = document.createElement("button");
    checkpointButton.type = "button";
    checkpointButton.setAttribute("data-wc-ignore", "true");
    checkpointButton.textContent = "📷 Add Checkpoint";
    Object.assign(checkpointButton.style, {
      position: "fixed", bottom: "16px", right: "16px", zIndex: "2147483646",
      background: "#111827", color: "#f3f4f6", border: "1px solid #374151",
      borderRadius: "8px", padding: "8px 14px", fontSize: "12px", fontWeight: "600",
      cursor: "pointer", boxShadow: "0 2px 8px rgba(0,0,0,0.3)", fontFamily: "sans-serif",
    });
    checkpointButton.addEventListener("click", startCheckpointSelection);
    document.documentElement.appendChild(checkpointButton);
  }

  function removeCheckpointButton() {
    if (checkpointButton) {
      checkpointButton.remove();
      checkpointButton = null;
    }
  }

  function startCheckpointSelection() {
    if (!lastActionId) {
      window.alert("Record at least one step before adding a checkpoint.");
      return;
    }

    const overlay = document.createElement("div");
    overlay.setAttribute("data-wc-ignore", "true");
    Object.assign(overlay.style, {
      position: "fixed", top: "0", left: "0", width: "100vw", height: "100vh",
      zIndex: "2147483647", cursor: "crosshair", background: "rgba(0,0,0,0.15)",
    });

    const rectEl = document.createElement("div");
    rectEl.setAttribute("data-wc-ignore", "true");
    Object.assign(rectEl.style, {
      position: "fixed", border: "2px dashed #22c55e", background: "rgba(34,197,94,0.15)",
      display: "none", zIndex: "2147483647",
    });

    document.documentElement.appendChild(overlay);
    document.documentElement.appendChild(rectEl);

    let startX = 0;
    let startY = 0;
    let dragging = false;

    function onMouseDown(event) {
      dragging = true;
      startX = event.clientX;
      startY = event.clientY;
      rectEl.style.display = "block";
      updateRect(event.clientX, event.clientY);
    }

    function updateRect(curX, curY) {
      const x = Math.min(startX, curX);
      const y = Math.min(startY, curY);
      const w = Math.abs(curX - startX);
      const h = Math.abs(curY - startY);
      rectEl.style.left = `${x}px`;
      rectEl.style.top = `${y}px`;
      rectEl.style.width = `${w}px`;
      rectEl.style.height = `${h}px`;
    }

    function onMouseMove(event) {
      if (!dragging) return;
      updateRect(event.clientX, event.clientY);
    }

    function onMouseUp(event) {
      if (!dragging) return cleanup();
      dragging = false;
      const x = Math.min(startX, event.clientX);
      const y = Math.min(startY, event.clientY);
      const w = Math.abs(event.clientX - startX);
      const h = Math.abs(event.clientY - startY);
      cleanup();
      if (w < 8 || h < 8) return;

      const region = {
        xPct: (x / window.innerWidth) * 100,
        yPct: (y / window.innerHeight) * 100,
        wPct: (w / window.innerWidth) * 100,
        hPct: (h / window.innerHeight) * 100,
      };
      chrome.runtime.sendMessage(
        { type: "capture_checkpoint", data: { actionId: lastActionId, region } },
        (response) => {
          if (!response || !response.ok) {
            window.alert("Could not save checkpoint: " + (response && response.error ? response.error : "unknown error"));
          }
        },
      );
    }

    function onKeyDown(event) {
      if (event.key === "Escape") cleanup();
    }

    function cleanup() {
      overlay.removeEventListener("mousedown", onMouseDown);
      overlay.removeEventListener("mousemove", onMouseMove);
      overlay.removeEventListener("mouseup", onMouseUp);
      window.removeEventListener("keydown", onKeyDown);
      overlay.remove();
      rectEl.remove();
    }

    overlay.addEventListener("mousedown", onMouseDown);
    overlay.addEventListener("mousemove", onMouseMove);
    overlay.addEventListener("mouseup", onMouseUp);
    window.addEventListener("keydown", onKeyDown);
  }

  try {
    chrome.runtime.sendMessage({ type: "get_status" }, (response) => {
      if (response) setRecording(Boolean(response.recording));
    });
  } catch {
    // Extension context can be invalidated during navigation.
  }
})();
