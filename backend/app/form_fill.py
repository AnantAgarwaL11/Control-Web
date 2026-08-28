"""Google Form parser and HTTP submission."""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import urlencode

import httpx

QUESTION_TYPES: dict[int, str] = {
    0: "short_answer",
    1: "paragraph",
    2: "multiple_choice",
    3: "dropdown",
    4: "checkboxes",
    5: "linear_scale",
    9: "date",
    10: "time",
    11: "file_upload",
    13: "file_upload",  # Google uses 13 for file upload in newer forms
}

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Cache-Control": "max-age=0",
}


def _parse_fb_data(data: list, action_url: str) -> dict[str, Any]:
    """Parse FB_PUBLIC_LOAD_DATA_ structure into our form schema."""
    form_meta = data[1]
    form_title = form_meta[8] if len(form_meta) > 8 and form_meta[8] else "Untitled Form"

    questions: list[dict[str, Any]] = []
    for item in (form_meta[1] if len(form_meta) > 1 and form_meta[1] else []):
        if not item or not isinstance(item, list) or len(item) < 4:
            continue
        q_type_int: int = item[3]
        if q_type_int not in QUESTION_TYPES:
            continue

        q: dict[str, Any] = {
            "id": item[0],
            "title": item[1] or "",
            "description": item[2] or "",
            "type": QUESTION_TYPES[q_type_int],
            "required": False,
            "options": [],
            "entry_id": None,
        }

        blocks = item[4] if len(item) > 4 and item[4] else []
        for block in (blocks or []):
            if not block:
                continue
            if block[0]:
                q["entry_id"] = str(block[0])
            if len(block) > 2 and block[2]:
                q["required"] = True
            if q_type_int in (2, 3, 4) and len(block) > 1 and block[1]:
                q["options"] = [opt[0] for opt in block[1] if opt and opt[0]]

        if q_type_int == 5:
            scale = item[9] if len(item) > 9 and item[9] else []
            q["scale_min"] = scale[0] if len(scale) > 0 else 1
            q["scale_max"] = scale[1] if len(scale) > 1 else 5
            q["scale_min_label"] = scale[2] if len(scale) > 2 else ""
            q["scale_max_label"] = scale[3] if len(scale) > 3 else ""

        questions.append(q)

    required_file_uploads = [
        q["title"] for q in questions
        if q["type"] == "file_upload" and q["required"]
    ]
    return {
        "title": form_title,
        "action_url": action_url,
        "questions": questions,
        "has_required_file_upload": bool(required_file_uploads),
        "required_file_upload_fields": required_file_uploads,
    }


def parse_form_from_data(fb_data_json: str, action_url: str) -> dict[str, Any]:
    """Parse a form from FB_PUBLIC_LOAD_DATA_ JSON string (obtained via Chrome MCP)."""
    data = json.loads(fb_data_json)
    # Derive action URL from the data if not provided
    if not action_url:
        try:
            form_meta = data[1]
            # Try to get the form ID from the data to build action URL
            fb_url = form_meta[10][0] if len(form_meta) > 10 and form_meta[10] else ""
            m = re.search(r"/forms/d/e/([^/]+)/", fb_url)
            if m:
                action_url = f"https://docs.google.com/forms/d/e/{m.group(1)}/formResponse"
        except Exception:
            pass
    return _parse_fb_data(data, action_url)


def parse_form(url: str) -> dict[str, Any]:
    """Fetch a public Google Form URL and return its field structure."""
    r = httpx.get(url, headers=_HEADERS, follow_redirects=True, timeout=15)

    # Redirected to Google sign-in — form requires authentication
    if "accounts.google.com" in str(r.url):
        raise ValueError("__sign_in_required__")

    if r.status_code != 200:
        raise ValueError(f"Could not fetch form (HTTP {r.status_code})")

    html = r.text
    match = re.search(r"var FB_PUBLIC_LOAD_DATA_ = (\[.+?\]);\s*</script>", html, re.DOTALL)
    if not match:
        raise ValueError(
            "Could not parse form data. Make sure the link is a public Google Form."
        )

    action_match = re.search(r'action="([^"]*formResponse[^"]*)"', html)
    if action_match:
        action_url = action_match.group(1)
    else:
        m = re.search(r"/forms/d/e/([^/]+)/", url)
        fid = m.group(1) if m else ""
        action_url = f"https://docs.google.com/forms/d/e/{fid}/formResponse"

    return _parse_fb_data(json.loads(match.group(1)), action_url)


async def _find_chrome_cdp_endpoint() -> str | None:
    """Probe common Chrome remote-debugging ports; return the HTTP base URL or WS URL.

    Chrome exposes /json/version (returns webSocketDebuggerUrl) and /json (list of tabs).
    We try both paths. If we get a WebSocket URL we return it directly so callers can
    pass it straight to Playwright's connect_over_cdp().
    """
    for port in (9222, 9223, 9224, 9229, 9230):
        base = f"http://localhost:{port}"
        try:
            async with httpx.AsyncClient() as client:
                # Path 1: /json/version — standard Chrome CDP info endpoint
                try:
                    r = await client.get(f"{base}/json/version", timeout=2.0)
                    if r.status_code == 200:
                        try:
                            data = r.json()
                            if "webSocketDebuggerUrl" in data:
                                return data["webSocketDebuggerUrl"]
                        except Exception:
                            pass
                        if "Chrome" in r.text:
                            return base
                except Exception:
                    pass

                # Path 2: /json — returns list of pages, each with webSocketDebuggerUrl
                try:
                    r = await client.get(f"{base}/json", timeout=2.0)
                    if r.status_code == 200:
                        try:
                            pages = r.json()
                            if isinstance(pages, list) and pages:
                                ws = pages[0].get("webSocketDebuggerUrl", "")
                                if ws:
                                    return ws
                        except Exception:
                            pass
                        if "Chrome" in r.text or "title" in r.text.lower():
                            return base
                except Exception:
                    pass
        except Exception:
            continue
    return None


async def fetch_form_via_new_tab(url: str) -> dict[str, Any]:
    """
    Fetch a sign-in-required Google Form by opening a NEW Chrome tab via Playwright CDP.
    Connects to the already-running Chrome (same instance as chrome-devtools-mcp).
    The user's existing tabs are never navigated.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        raise ValueError(
            "playwright not installed — run: pip install playwright  (inside the backend venv)"
        )

    endpoint = await _find_chrome_cdp_endpoint()
    if not endpoint:
        raise ValueError(
            "Chrome remote debugging is not available. "
            "Make sure Chrome is running (the WebControl app connects to it automatically)."
        )

    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(endpoint)
        raw: str | None = None
        try:
            if not browser.contexts:
                raise ValueError(
                    "No browser contexts found — try reopening Chrome with the extension active."
                )
            # Use the first (default) context which has the user's signed-in Google cookies
            ctx = browser.contexts[0]
            page = await ctx.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                # Wait for Google Forms JS to set FB_PUBLIC_LOAD_DATA_
                await asyncio.sleep(1)
                raw = await page.evaluate(
                    "() => JSON.stringify({"
                    "  data: window.FB_PUBLIC_LOAD_DATA_,"
                    "  action: (document.querySelector('form[action]') || {}).action || ''"
                    "})"
                )
            finally:
                await page.close()
        finally:
            pass  # don't close browser — we don't own it

    if not raw or raw in ("null", "{}"):
        raise ValueError(
            "Could not read form data. Make sure you are signed in to Google in Chrome."
        )

    extracted = json.loads(raw)
    fb_data = extracted.get("data")
    action_url = extracted.get("action", "") or ""

    if not fb_data:
        raise ValueError(
            "Form data not found on page. The form may not have loaded correctly."
        )

    return _parse_fb_data(fb_data, action_url)


def build_form_body(responses: list[dict[str, Any]]) -> str:
    """Build a URL-encoded form body from response list."""
    pairs: list[tuple[str, str]] = []
    for r in responses:
        eid = r.get("entry_id")
        val = r.get("value")
        if not eid or val is None or val == "" or val == []:
            continue
        key = f"entry.{eid}"
        if isinstance(val, list):
            for v in val:
                pairs.append((key, str(v)))
        else:
            pairs.append((key, str(val)))
    return urlencode(pairs)


def submit_form(action_url: str, responses: list[dict[str, Any]]) -> int:
    """POST answers to the Google Form submission endpoint. Returns HTTP status code (0 on exception)."""
    body = build_form_body(responses)
    if not body:
        return 0
    try:
        resp = httpx.post(
            action_url,
            content=body,
            headers={**_HEADERS, "Content-Type": "application/x-www-form-urlencoded"},
            follow_redirects=True,
            timeout=15,
        )
        return resp.status_code
    except Exception:
        return 0
