import unittest

from app import bolofy, main


class CalcCostTests(unittest.TestCase):
    def test_known_model_computes_correct_rate(self):
        cost = bolofy._calc_cost("gemini-2.5-pro", input_tokens=1_000_000, output_tokens=1_000_000)
        self.assertAlmostEqual(cost, 1.25 + 10.0)

    def test_different_known_models_use_different_rates(self):
        gemini_flash_cost = bolofy._calc_cost("gemini-2.5-flash", input_tokens=1_000_000, output_tokens=0)
        groq_cost = bolofy._calc_cost("meta-llama/llama-4-scout-17b-16e-instruct", input_tokens=1_000_000, output_tokens=0)
        self.assertAlmostEqual(gemini_flash_cost, 0.30)
        self.assertAlmostEqual(groq_cost, 0.11)
        self.assertNotEqual(gemini_flash_cost, groq_cost)

    def test_unknown_model_is_zero_cost(self):
        cost = bolofy._calc_cost("llama3.2", input_tokens=1_000_000, output_tokens=1_000_000)
        self.assertEqual(cost, 0.0)

    def test_zero_tokens_is_zero_cost(self):
        cost = bolofy._calc_cost("gemini-2.5-pro", input_tokens=0, output_tokens=0)
        self.assertEqual(cost, 0.0)


class ModelForProviderTests(unittest.TestCase):
    def test_groq_provider_returns_groq_model(self):
        self.assertEqual(main._model_for_provider("groq"), main.settings.groq_model)

    def test_ollama_provider_returns_ollama_model(self):
        self.assertEqual(main._model_for_provider("ollama"), main.settings.ollama_model)

    def test_gemini_and_unknown_providers_return_gemini_model(self):
        self.assertEqual(main._model_for_provider("gemini"), main.settings.gemini_model)
        self.assertEqual(main._model_for_provider("something-else"), main.settings.gemini_model)


class LogMessageNoOpTests(unittest.IsolatedAsyncioTestCase):
    async def test_log_message_is_a_no_op_without_an_active_session(self):
        bolofy._token = None
        bolofy._session_id = None
        # Should return immediately without raising or making any network call.
        await bolofy.log_message("hello", "assistant", input_tokens=100, output_tokens=50, model="gemini-2.5-pro")


class ChitchatDetectionTests(unittest.TestCase):
    def test_greetings_are_chitchat(self):
        for text in ["hi", "Hello", "hey there!", "Good morning", "yo", "howdy"]:
            self.assertTrue(main._is_chitchat(text), text)

    def test_thanks_and_acknowledgements_are_chitchat(self):
        for text in ["thanks", "Thank you so much", "ok", "okay!", "cool", "got it", "perfect"]:
            self.assertTrue(main._is_chitchat(text), text)

    def test_farewells_and_meta_questions_are_chitchat(self):
        for text in ["bye", "see you later", "who are you?", "what can you do?", "help"]:
            self.assertTrue(main._is_chitchat(text), text)

    def test_real_tasks_are_not_chitchat(self):
        for text in [
            "open google.com and search for cats",
            "check my gmail inbox",
            "go",
            "hi, can you open youtube and search for lofi music",
            "take a screenshot of this page",
            "fill the form with my details",
        ]:
            self.assertFalse(main._is_chitchat(text), text)
