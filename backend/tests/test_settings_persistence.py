import json
import tempfile
import unittest
from pathlib import Path

from app import config


class SettingsPersistenceTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._original_path = config.PERSISTED_SETTINGS_PATH
        config.PERSISTED_SETTINGS_PATH = Path(self._tmpdir.name) / "settings.json"
        self._original_gemini_api_key = config.settings.gemini_api_key
        self._original_ai_provider = config.settings.ai_provider

    def tearDown(self):
        config.PERSISTED_SETTINGS_PATH = self._original_path
        config.settings.gemini_api_key = self._original_gemini_api_key
        config.settings.ai_provider = self._original_ai_provider
        self._tmpdir.cleanup()

    def test_save_writes_only_persistable_fields(self):
        config.save_persisted_settings({"gemini_api_key": "secret", "host": "should-not-persist"})
        data = json.loads(config.PERSISTED_SETTINGS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data, {"gemini_api_key": "secret"})

    def test_save_merges_with_existing_file_instead_of_overwriting(self):
        config.save_persisted_settings({"gemini_api_key": "secret"})
        config.save_persisted_settings({"ai_provider": "groq"})
        data = json.loads(config.PERSISTED_SETTINGS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data, {"gemini_api_key": "secret", "ai_provider": "groq"})

    def test_load_persisted_settings_applies_saved_values(self):
        config.save_persisted_settings({"gemini_api_key": "secret", "ai_provider": "groq"})
        config.settings.gemini_api_key = ""
        config.settings.ai_provider = "gemini"

        config._load_persisted_settings()

        self.assertEqual(config.settings.gemini_api_key, "secret")
        self.assertEqual(config.settings.ai_provider, "groq")

    def test_load_persisted_settings_is_a_noop_when_file_missing(self):
        config.settings.ai_provider = "gemini"
        config._load_persisted_settings()
        self.assertEqual(config.settings.ai_provider, "gemini")

    def test_gmail_accounts_are_persistable(self):
        accounts = '[{"email": "test@gmail.com", "access_token": "tok", "refresh_token": "ref", "token_expiry": 0}]'
        config.save_persisted_settings({"gmail_accounts": accounts, "gmail_active_account": "test@gmail.com"})
        data = json.loads(config.PERSISTED_SETTINGS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data["gmail_accounts"], accounts)
        self.assertEqual(data["gmail_active_account"], "test@gmail.com")

    def test_google_client_id_is_not_persistable(self):
        config.save_persisted_settings({"google_client_id": "should-not-persist"})
        if config.PERSISTED_SETTINGS_PATH.exists():
            data = json.loads(config.PERSISTED_SETTINGS_PATH.read_text(encoding="utf-8"))
            self.assertNotIn("google_client_id", data)
