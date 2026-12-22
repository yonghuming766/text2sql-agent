from __future__ import annotations

import unittest
from dataclasses import replace

import support
from app.errors import ProviderSelectionError, ProviderUnavailableError
from app.providers import (
    OFFLINE_PROVIDER_ID,
    OPENAI_PROVIDER_ID,
    build_provider,
    default_provider_id,
    normalize_provider_name,
    openai_configured,
)
from app.providers.base import SQLGeneration, SQLProvider
from app.providers.offline_rules import OfflineRuleProvider
from app.providers.openai_compat import (
    OpenAICompatibleProvider,
    extract_sql_from_text,
    missing_openai_env,
)


class ProviderSelectionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = support.temp_dir("providers_")
        self.tmp = support.Path(self._tmp.name)
        self.settings = support.make_settings(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def configured(self, **overrides):
        base = dict(
            openai_base_url="https://llm.example.test/v1",
            openai_api_key="sk-test-secret-not-a-real-key",
            openai_model="demo-model",
        )
        base.update(overrides)
        return replace(self.settings, **base)

    def test_unconfigured_defaults_to_offline_and_lists_missing_env_names(self):
        self.assertFalse(openai_configured(self.settings))
        self.assertEqual(
            missing_openai_env(self.settings),
            ["T2S_LLM_BASE_URL", "T2S_LLM_API_KEY", "T2S_LLM_MODEL"],
        )
        self.assertEqual(default_provider_id(self.settings), OFFLINE_PROVIDER_ID)
        provider = build_provider("auto", self.settings)
        self.assertIsInstance(provider, OfflineRuleProvider)
        self.assertFalse(provider.is_llm)

    def test_explicit_llm_request_without_config_does_not_fall_back(self):
        with self.assertRaises(ProviderUnavailableError) as ctx:
            build_provider("openai_compatible", self.settings)
        message = str(ctx.exception)
        self.assertIn("T2S_LLM_BASE_URL", message)
        self.assertIn("T2S_LLM_API_KEY", message)
        self.assertIn("T2S_LLM_MODEL", message)
        self.assertEqual(ctx.exception.code, "provider_unavailable")
        with self.assertRaises(ProviderUnavailableError):
            build_provider("llm", self.settings)

    def test_openai_configured_auto_selects_llm_but_explicit_offline_is_honoured(self):
        settings = self.configured()
        self.assertTrue(openai_configured(settings))
        self.assertEqual(default_provider_id(settings), OPENAI_PROVIDER_ID)
        provider = build_provider("auto", settings)
        self.assertIsInstance(provider, OpenAICompatibleProvider)
        self.assertTrue(provider.is_llm)
        self.assertEqual(provider.public_info()["kind"], "openai_compatible_llm")
        self.assertEqual(provider.public_info()["model"], "demo-model")
        self.assertNotIn("sk-test-secret", repr(provider.public_info()))
        self.assertNotIn("sk-test-secret", repr(provider))
        explicit = build_provider("offline", settings)
        self.assertIsInstance(explicit, OfflineRuleProvider)

    def test_aliases_and_unknown_provider_errors(self):
        self.assertEqual(normalize_provider_name("offline"), OFFLINE_PROVIDER_ID)
        self.assertEqual(normalize_provider_name("rules"), OFFLINE_PROVIDER_ID)
        self.assertEqual(normalize_provider_name("llm"), OPENAI_PROVIDER_ID)
        self.assertEqual(normalize_provider_name("openai-compatible"), OPENAI_PROVIDER_ID)
        self.assertEqual(normalize_provider_name("auto"), "auto")
        with self.assertRaises(ProviderSelectionError):
            normalize_provider_name("some-other-provider")
        with self.assertRaises(ProviderSelectionError):
            build_provider("some-other-provider", self.settings)

    def test_partial_configuration_is_still_unavailable(self):
        partial = replace(self.settings, openai_base_url="https://x.test/v1")
        self.assertFalse(openai_configured(partial))
        self.assertEqual(
            missing_openai_env(partial), ["T2S_LLM_API_KEY", "T2S_LLM_MODEL"]
        )
        whitespace = replace(
            self.configured(), openai_api_key="   ", openai_model="  "
        )
        self.assertEqual(
            missing_openai_env(whitespace), ["T2S_LLM_API_KEY", "T2S_LLM_MODEL"]
        )
        # "auto" stays on the safe offline default for partial configuration...
        self.assertEqual(default_provider_id(partial), OFFLINE_PROVIDER_ID)
        self.assertIsInstance(build_provider("auto", partial), OfflineRuleProvider)
        # ...but explicitly requesting the LLM provider must report it unavailable.
        with self.assertRaises(ProviderUnavailableError):
            build_provider("openai_compatible", partial)

    def test_provider_base_contract_and_sql_generation_value_object(self):
        class Dummy(SQLProvider):
            provider_id = "dummy"
            kind = "dummy_kind"
            display_name = "Dummy"

            def generate(self, question, feedback=None):
                return SQLGeneration(sql="SELECT 1")

        provider = Dummy()
        self.assertFalse(provider.is_llm)
        self.assertEqual(
            provider.public_info(),
            {
                "id": "dummy",
                "kind": "dummy_kind",
                "display_name": "Dummy",
                "is_llm": False,
                "model": None,
            },
        )
        self.assertEqual(provider.generate("q").sql, "SELECT 1")
        self.assertIsNone(SQLGeneration(sql=None).sql)

    def test_extract_sql_from_text_handles_plain_and_fenced_responses(self):
        self.assertEqual(extract_sql_from_text(" SELECT 1 "), "SELECT 1")
        self.assertEqual(extract_sql_from_text("```sql\nSELECT 1;\n```"), "SELECT 1;")
        self.assertEqual(extract_sql_from_text("```SQLITE\nSELECT 2\n```"), "SELECT 2")
        self.assertEqual(
            extract_sql_from_text("Here is the query:\n```sql\nSELECT 3\n```\nDone"),
            "SELECT 3",
        )
        self.assertEqual(extract_sql_from_text(""), "")
        self.assertEqual(extract_sql_from_text(None), "")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
