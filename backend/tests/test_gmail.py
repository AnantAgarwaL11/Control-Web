import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import config, gmail


class GmailStatusTests(unittest.TestCase):
    def setUp(self):
        self._orig = {k: getattr(config.settings, k) for k in (
            "gmail_access_token", "gmail_refresh_token",
            "gmail_connected_email", "gmail_token_expiry",
        )}

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(config.settings, k, v)

    def test_not_connected_when_tokens_empty(self):
        config.settings.gmail_access_token = ""
        config.settings.gmail_refresh_token = ""
        config.settings.gmail_connected_email = ""
        result = gmail.get_status()
        self.assertFalse(result["connected"])
        self.assertIsNone(result["email"])

    def test_connected_when_tokens_present(self):
        config.settings.gmail_access_token = "tok"
        config.settings.gmail_refresh_token = "ref"
        config.settings.gmail_connected_email = "user@gmail.com"
        result = gmail.get_status()
        self.assertTrue(result["connected"])
        self.assertEqual(result["email"], "user@gmail.com")

    def test_disconnect_clears_tokens(self):
        config.settings.gmail_access_token = "tok"
        config.settings.gmail_refresh_token = "ref"
        config.settings.gmail_connected_email = "user@gmail.com"
        config.settings.gmail_token_expiry = 9999999.0
        tmp = tempfile.TemporaryDirectory()
        orig = config.PERSISTED_SETTINGS_PATH
        config.PERSISTED_SETTINGS_PATH = Path(tmp.name) / "settings.json"
        try:
            with patch("httpx.post"):
                gmail.disconnect()
            self.assertEqual(config.settings.gmail_access_token, "")
            self.assertEqual(config.settings.gmail_refresh_token, "")
            self.assertEqual(config.settings.gmail_connected_email, "")
            self.assertEqual(config.settings.gmail_token_expiry, 0.0)
        finally:
            config.PERSISTED_SETTINGS_PATH = orig
            tmp.cleanup()


class DecodeBodyTests(unittest.TestCase):
    @staticmethod
    def _enc(text: str) -> str:
        return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")

    def test_plain_text_decoded(self):
        payload = {"mimeType": "text/plain", "body": {"data": self._enc("Hello world")}}
        self.assertEqual(gmail._decode_body(payload), "Hello world")

    def test_html_strips_tags(self):
        payload = {"mimeType": "text/html", "body": {"data": self._enc("<p>Hello <b>world</b></p>")}}
        result = gmail._decode_body(payload)
        self.assertNotIn("<", result)
        self.assertIn("Hello", result)

    def test_multipart_prefers_plain_over_html(self):
        plain = self._enc("Plain version")
        html = self._enc("<p>HTML version</p>")
        payload = {
            "mimeType": "multipart/alternative",
            "body": {},
            "parts": [
                {"mimeType": "text/html", "body": {"data": html}},
                {"mimeType": "text/plain", "body": {"data": plain}},
            ],
        }
        self.assertEqual(gmail._decode_body(payload), "Plain version")

    def test_empty_payload_returns_empty_string(self):
        self.assertEqual(gmail._decode_body({}), "")


class BuildRawMessageTests(unittest.TestCase):
    def test_decodable_mime_with_correct_headers(self):
        raw = gmail._build_raw_message("to@test.com", "Hello", "Body text")
        decoded = base64.urlsafe_b64decode(raw + "==").decode()
        self.assertIn("to@test.com", decoded)
        self.assertIn("Hello", decoded)
        self.assertIn("Body text", decoded)

    def test_reply_headers_included_when_provided(self):
        raw = gmail._build_raw_message("to@test.com", "Re: Test", "Reply", "msg-id-123")
        decoded = base64.urlsafe_b64decode(raw + "==").decode()
        self.assertIn("In-Reply-To: msg-id-123", decoded)
        self.assertIn("References: msg-id-123", decoded)

    def test_no_reply_headers_when_not_provided(self):
        raw = gmail._build_raw_message("to@test.com", "New", "Body")
        decoded = base64.urlsafe_b64decode(raw + "==").decode()
        self.assertNotIn("In-Reply-To", decoded)


if __name__ == "__main__":
    unittest.main()
