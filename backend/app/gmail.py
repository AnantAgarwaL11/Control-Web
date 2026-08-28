"""Gmail OAuth + API integration (multi-account)."""
from __future__ import annotations

import base64
import json
import os
import re
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

import httpx
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

from app.config import save_persisted_settings, settings

# Allow HTTP redirect URI for local dev (oauthlib rejects non-HTTPS by default)
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.modify",
]
REDIRECT_URI = "http://127.0.0.1:8000/api/email/auth/callback"

# Reuse the same Flow instance so the PKCE code_verifier generated in
# get_auth_url() is still present when exchange_code() calls fetch_token().
_pending_flow: Flow | None = None


# ---------------------------------------------------------------------------
# Multi-account helpers
# ---------------------------------------------------------------------------

def _get_accounts() -> list[dict]:
    try:
        return json.loads(settings.gmail_accounts or "[]")
    except Exception:
        return []


def _save_accounts(accounts: list[dict], force_active: str | None = None) -> None:
    data = json.dumps(accounts)
    settings.gmail_accounts = data

    emails = {a["email"] for a in accounts}
    if force_active and force_active in emails:
        settings.gmail_active_account = force_active
    elif settings.gmail_active_account not in emails:
        settings.gmail_active_account = accounts[0]["email"] if accounts else ""

    save_persisted_settings({
        "gmail_accounts": data,
        "gmail_active_account": settings.gmail_active_account,
    })


# ---------------------------------------------------------------------------
# OAuth
# ---------------------------------------------------------------------------

def _client_config() -> dict:
    return {
        "web": {
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }


def get_auth_url() -> str:
    global _pending_flow
    _pending_flow = Flow.from_client_config(_client_config(), scopes=SCOPES, redirect_uri=REDIRECT_URI)
    auth_url, _ = _pending_flow.authorization_url(access_type="offline", prompt="consent")
    return auth_url


def exchange_code(code: str) -> None:
    global _pending_flow
    flow = _pending_flow or Flow.from_client_config(_client_config(), scopes=SCOPES, redirect_uri=REDIRECT_URI)
    flow.fetch_token(code=code)
    _pending_flow = None
    creds = flow.credentials
    expiry = creds.expiry.timestamp() if creds.expiry else 0.0
    email = _fetch_connected_email(creds)

    accounts = _get_accounts()
    for acc in accounts:
        if acc["email"] == email:
            acc["access_token"] = creds.token
            acc["refresh_token"] = creds.refresh_token or acc.get("refresh_token", "")
            acc["token_expiry"] = expiry
            break
    else:
        accounts.append({
            "email": email,
            "access_token": creds.token,
            "refresh_token": creds.refresh_token or "",
            "token_expiry": expiry,
        })
    _save_accounts(accounts, force_active=email)


def _fetch_connected_email(creds: Credentials) -> str:
    try:
        svc = build("gmail", "v1", credentials=creds)
        profile = svc.users().getProfile(userId="me").execute()
        return profile.get("emailAddress", "")
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Status / disconnect / switch
# ---------------------------------------------------------------------------

def get_status() -> dict[str, Any]:
    accounts = _get_accounts()
    connected = len(accounts) > 0
    return {
        "connected": connected,
        "accounts": [{"email": a["email"]} for a in accounts],
        "active_account": settings.gmail_active_account or None,
        "email": settings.gmail_active_account or None,
    }


def set_active_account(email: str) -> None:
    accounts = _get_accounts()
    if not any(a["email"] == email for a in accounts):
        raise ValueError(f"Account not connected: {email}")
    settings.gmail_active_account = email
    save_persisted_settings({"gmail_active_account": email})


def disconnect(email: str) -> None:
    accounts = _get_accounts()
    target = next((a for a in accounts if a["email"] == email), None)
    if target:
        try:
            httpx.post(
                "https://oauth2.googleapis.com/revoke",
                params={"token": target["access_token"]},
                timeout=5.0,
            )
        except Exception:
            pass
    accounts = [a for a in accounts if a["email"] != email]
    _save_accounts(accounts)


# ---------------------------------------------------------------------------
# Credentials / service
# ---------------------------------------------------------------------------

def _get_credentials(account: str | None = None) -> Credentials:
    target = account or settings.gmail_active_account
    accounts = _get_accounts()
    acc = next((a for a in accounts if a["email"] == target), None)
    if not acc:
        raise ValueError(f"No Gmail account connected: {target!r}")

    creds = Credentials(
        token=acc["access_token"],
        refresh_token=acc["refresh_token"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        scopes=SCOPES,
    )
    if acc["token_expiry"] and time.time() >= acc["token_expiry"] - 60:
        creds.refresh(Request())
        expiry = creds.expiry.timestamp() if creds.expiry else 0.0
        acc["access_token"] = creds.token
        acc["token_expiry"] = expiry
        _save_accounts(accounts)
    return creds


def _get_service(account: str | None = None):
    return build("gmail", "v1", credentials=_get_credentials(account))


# ---------------------------------------------------------------------------
# Gmail API
# ---------------------------------------------------------------------------

def list_messages(
    label: str = "INBOX",
    q: str = "",
    max_results: int = 20,
    page_token: str | None = None,
    account: str | None = None,
) -> dict[str, Any]:
    svc = _get_service(account)
    params: dict[str, Any] = {"userId": "me", "labelIds": [label], "maxResults": max_results}
    if q:
        params["q"] = q
    if page_token:
        params["pageToken"] = page_token
    result = svc.users().messages().list(**params).execute()
    messages = []
    for ref in result.get("messages", []):
        msg = svc.users().messages().get(
            userId="me", id=ref["id"], format="metadata",
            metadataHeaders=["From", "Subject", "Date"],
        ).execute()
        hdrs = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
        messages.append({
            "id": msg["id"],
            "threadId": msg["threadId"],
            "snippet": msg.get("snippet", ""),
            "unread": "UNREAD" in msg.get("labelIds", []),
            "from": hdrs.get("From", ""),
            "subject": hdrs.get("Subject", "(no subject)"),
            "date": hdrs.get("Date", ""),
        })
    return {"messages": messages, "nextPageToken": result.get("nextPageToken")}


def get_message(message_id: str, account: str | None = None) -> dict[str, Any]:
    svc = _get_service(account)
    msg = svc.users().messages().get(userId="me", id=message_id, format="full").execute()
    hdrs = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
    return {
        "id": msg["id"],
        "threadId": msg["threadId"],
        "snippet": msg.get("snippet", ""),
        "unread": "UNREAD" in msg.get("labelIds", []),
        "from": hdrs.get("From", ""),
        "to": hdrs.get("To", ""),
        "subject": hdrs.get("Subject", "(no subject)"),
        "date": hdrs.get("Date", ""),
        "body": _decode_body(msg.get("payload", {})),
    }


def _decode_body(payload: dict) -> str:
    mime = payload.get("mimeType", "")
    data = payload.get("body", {}).get("data", "")
    if data:
        decoded = base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")
        if mime == "text/plain":
            return decoded
        if mime == "text/html":
            return re.sub(r"<[^>]+>", "", decoded)
    for part in payload.get("parts", []):
        if part.get("mimeType") == "text/plain":
            result = _decode_body(part)
            if result:
                return result
    for part in payload.get("parts", []):
        result = _decode_body(part)
        if result:
            return result
    return ""


def _build_raw_message(
    to: str, subject: str, body: str, reply_to_message_id: str | None = None
) -> str:
    msg = MIMEMultipart()
    msg["To"] = to
    msg["Subject"] = subject
    if reply_to_message_id:
        msg["In-Reply-To"] = reply_to_message_id
        msg["References"] = reply_to_message_id
    msg.attach(MIMEText(body, "plain"))
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def send_message(
    to: str, subject: str, body: str,
    reply_to_message_id: str | None = None,
    account: str | None = None,
) -> dict[str, Any]:
    svc = _get_service(account)
    raw = _build_raw_message(to, subject, body, reply_to_message_id)
    result = svc.users().messages().send(userId="me", body={"raw": raw}).execute()
    return {"id": result["id"], "threadId": result.get("threadId")}


def create_draft(
    to: str, subject: str, body: str,
    reply_to_message_id: str | None = None,
    account: str | None = None,
) -> dict[str, Any]:
    svc = _get_service(account)
    raw = _build_raw_message(to, subject, body, reply_to_message_id)
    result = svc.users().drafts().create(
        userId="me", body={"message": {"raw": raw}}
    ).execute()
    return {"id": result["id"]}


def list_labels(account: str | None = None) -> list[dict[str, str]]:
    svc = _get_service(account)
    result = svc.users().labels().list(userId="me").execute()
    return [{"id": lbl["id"], "name": lbl["name"]} for lbl in result.get("labels", [])]
