"""The provider configuration names one endpoint, and never mixes two keys."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from intelligence.autonomy import providers


class ProfileTests(unittest.TestCase):
    def test_groq_is_the_default_provider(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = providers.load_model_settings()
        self.assertEqual(settings.provider, "groq")
        self.assertEqual(settings.model, "openai/gpt-oss-120b")
        self.assertEqual(settings.fallback_model, "openai/gpt-oss-20b")
        self.assertEqual(settings.api_key_env, "GROQ_API_KEY")
        self.assertTrue(settings.api_url.startswith("https://api.groq.com/"))

    def test_gemini_is_still_described_with_its_own_variables(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = providers.load_model_settings(provider="gemini")
        self.assertEqual(settings.api_key_env, "GEMINI_API_KEY")
        self.assertIn("generativelanguage.googleapis.com", settings.api_url)

    def test_each_provider_reads_only_its_own_variables(self) -> None:
        environment = {
            "GROQ_MODEL": "openai/gpt-oss-20b",
            "GEMINI_MODEL": "gemini-3.8-flash",
        }
        with patch.dict(os.environ, environment, clear=True):
            groq = providers.load_model_settings()
            gemini = providers.load_model_settings(provider="gemini")
        self.assertEqual(groq.model, "openai/gpt-oss-20b")
        self.assertEqual(gemini.model, "gemini-3.8-flash")

    def test_the_provider_variable_selects_the_profile(self) -> None:
        with patch.dict(os.environ, {"MOMO_MODEL_PROVIDER": "gemini"}, clear=True):
            settings = providers.load_model_settings()
        self.assertEqual(settings.provider, "gemini")
        self.assertEqual(settings.api_key_env, "GEMINI_API_KEY")

    def test_an_unknown_provider_is_refused(self) -> None:
        with patch.dict(os.environ, {"MOMO_MODEL_PROVIDER": "openai"}, clear=True):
            with self.assertRaises(ValueError) as caught:
                providers.load_model_settings()
        self.assertIn("unknown model provider", str(caught.exception))

    def test_the_chain_lists_the_fallback_once(self) -> None:
        with patch.dict(os.environ, {"GROQ_FALLBACK_MODEL": "openai/gpt-oss-120b"}, clear=True):
            settings = providers.load_model_settings()
        self.assertEqual(settings.chain, ("openai/gpt-oss-120b",))


if __name__ == "__main__":
    unittest.main()
