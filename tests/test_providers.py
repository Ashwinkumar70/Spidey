import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

from ai.brain import FRIENDLY_UNAVAILABLE, SpideyBrain
from ai.gemini_provider import GeminiProvider
from ai.ollama_provider import OllamaError, OllamaProvider
from ai.openai_provider import OpenAIError, OpenAIProvider
from ai.provider_manager import ProviderManager
from tests.support import isolated_dashboard


def setUpModule():
    global app
    app = isolated_dashboard()


class ProvidersTests(unittest.TestCase):
    def test_ollama_thinking_channel(self):
        provider = OllamaProvider()

        def payload(model, detail):
            return json.loads(provider._build_payload([], model, detail, stream=True))

        self.assertTrue(payload("qwen3:4b", False)["think"])
        self.assertTrue(payload("qwen3:4b", True)["think"])
        self.assertNotIn("think", payload("llama3:8b", False))

    def test_demo(self):
        offline = {"connected": False, "models": [], "has_model": False, "model": "qwen3:4b"}
        with (
            patch.object(app, "KEY", ""),
            patch.object(app, "GEMINI_KEY", ""),
            patch.object(app.BRAIN.manager, "preferred_provider", "openai"),
            patch.object(app.BRAIN.manager.ollama, "check_health", return_value=offline),
        ):
            self.assertIn("வணக்கம்", app.answer("வணக்கம்", "ta", False))
            self.assertEqual(app.answer("Explain Java", "en", True), FRIENDLY_UNAVAILABLE)
            self.assertIn("Local time", app.answer("Time", "en", False))

    def test_api(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = (
            b'{"output":[{"content":[{"type":"output_text","text":"ok"}]}]}'
        )
        offline = {"connected": False, "models": [], "has_model": False, "model": "qwen3:4b"}
        with (
            patch.object(app, "KEY", "dummy"),
            patch.object(app, "GEMINI_KEY", ""),
            patch.object(app.BRAIN.manager, "preferred_provider", "openai"),
            patch.object(app.BRAIN.manager.ollama, "check_health", return_value=offline),
            patch("urllib.request.urlopen", return_value=response) as call,
        ):
            self.assertEqual(app.answer("Java na enna", "ta", False), "ok")
            body = json.loads(call.call_args.args[0].data)
            self.assertIn("Reply in Tamil", body["instructions"])
            self.assertFalse(body["store"])

    def test_provider_priority_and_explicit_selection(self):
        ollama = OllamaProvider()
        openai_cfg = OpenAIProvider(api_key="sk-test")
        online_ollama = {
            "connected": True,
            "models": ["qwen3:4b"],
            "has_model": True,
            "model": "qwen3:4b",
        }

        # Default: Ollama fallback is disabled; Ollama is never contacted
        mgr_default = ProviderManager(ollama=ollama, openai=openai_cfg, persist=False)
        self.assertFalse(mgr_default.enable_ollama_fallback)
        with patch.object(
            ollama, "check_health", side_effect=AssertionError("Ollama must not be contacted")
        ) as _:
            st = mgr_default.get_status()
            self.assertEqual(st["provider"], "OpenAI")
            self.assertEqual(st["status_label"], "OpenAI Cloud — Connected")
            self.assertTrue(st["connected"])

        mgr_default_nokey = ProviderManager(
            ollama=ollama, openai=OpenAIProvider(api_key=""), persist=False
        )
        with patch.object(
            ollama, "check_health", side_effect=AssertionError("Ollama must not be contacted")
        ) as _:
            st = mgr_default_nokey.get_status()
            self.assertFalse(st["connected"])
            self.assertEqual(st["status_label"], "OpenAI Cloud — Connection error")

        # When fallback is enabled and user switches providers dynamically:
        mgr = ProviderManager(
            ollama=ollama, openai=openai_cfg, enable_ollama_fallback=True, persist=False
        )
        with patch.object(ollama, "check_health", return_value=online_ollama):
            st = mgr.get_status()
            self.assertEqual(st["provider"], "OpenAI")
            self.assertEqual(st["status_label"], "OpenAI Cloud — Connected")

            # Explicit switch to Ollama is respected
            st_ol = mgr.set_provider("ollama")
            self.assertEqual(st_ol["provider"], "Ollama")
            self.assertEqual(st_ol["status_label"], "Ollama Local — Active")

            # Explicit switch back to OpenAI is respected
            st_oa = mgr.set_provider("openai")
            self.assertEqual(st_oa["provider"], "OpenAI")

        # Connection error when neither is available
        offline_ollama = {"connected": False, "models": [], "has_model": False, "model": "qwen3:4b"}
        mgr_no_key = ProviderManager(
            ollama=ollama,
            openai=OpenAIProvider(api_key=""),
            preferred_provider="ollama",
            enable_ollama_fallback=True,
            persist=False,
        )
        with patch.object(ollama, "check_health", return_value=offline_ollama):
            st = mgr_no_key.get_status(force_refresh=True)
            self.assertFalse(st["connected"])
            self.assertEqual(st["status_label"], "Ollama Local — Service unavailable")

    def test_openai_streaming_incremental_and_completed(self):
        sse_lines = [
            b"event: response.output_text.delta\n",
            b'data: {"type":"response.output_text.delta","delta":"Hello "}\n',
            b"\n",
            b"event: response.output_text.delta\n",
            b'data: {"type":"response.output_text.delta","delta":"Ashwin!"}\n',
            b"\n",
            b"data: {malformed-json\n",
            b"\n",
            b"event: response.completed\n",
            b'data: {"type":"response.completed","response":{"output":[]}}\n',
            b"\n",
        ]
        mock_resp = MagicMock()
        mock_resp.__enter__.return_value = iter(sse_lines)

        provider = OpenAIProvider(api_key="sk-test", default_model="gpt-6.1-terra")
        with patch("urllib.request.urlopen", return_value=mock_resp) as call:
            chunks = list(provider.stream_chat("Hi", "Be helpful"))
            self.assertEqual(chunks, ["Hello ", "Ashwin!"])
            req = call.call_args.args[0]
            body = json.loads(req.data)
            self.assertTrue(body["stream"])
            self.assertFalse(body["store"])
            self.assertEqual(body["model"], "gpt-6.1-terra")

    def test_openai_streaming_errors_and_cancellation(self):
        # Cancellation stops reading early
        sse_lines = [
            b'data: {"type":"response.output_text.delta","delta":"Part 1"}\n',
            b"\n",
            b'data: {"type":"response.output_text.delta","delta":"Part 2"}\n',
            b"\n",
        ]
        mock_resp = MagicMock()
        mock_resp.__enter__.return_value = iter(sse_lines)
        provider = OpenAIProvider(api_key="sk-test")
        calls = {"n": 0}

        def cancelled():
            calls["n"] += 1
            return calls["n"] > 3

        with patch("urllib.request.urlopen", return_value=mock_resp):
            chunks = list(provider.stream_chat("Hi", "Sys", is_cancelled=cancelled))
            self.assertEqual(chunks, ["Part 1"])

        # Failed SSE event raises OpenAIError
        fail_lines = [
            b'data: {"type":"response.failed","response":{"error":{"message":"Quota exceeded"}}}\n',
            b"\n",
        ]
        fail_resp = MagicMock()
        fail_resp.__enter__.return_value = iter(fail_lines)
        with patch("urllib.request.urlopen", return_value=fail_resp):
            with self.assertRaises(OpenAIError) as ctx:
                list(provider.stream_chat("Hi", "Sys"))
            self.assertIn("Quota exceeded", str(ctx.exception))

        # HTTP error raises OpenAIError without leaking key
        with patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.HTTPError("url", 401, "Unauthorized", {}, None),
        ):
            with self.assertRaises(OpenAIError) as ctx:
                list(provider.stream_chat("Hi", "Sys"))
            self.assertIn("401", str(ctx.exception))
            self.assertNotIn("sk-test", str(ctx.exception))

    def test_conversation_history_reaches_openai(self):
        ollama = OllamaProvider()
        openai_cfg = OpenAIProvider(api_key="sk-test")
        brain = SpideyBrain(
            ProviderManager(ollama=ollama, openai=openai_cfg, preferred_provider="openai", persist=False)
        )

        history = [
            {"role": "user", "text": "My name is Ashwin"},
            {"role": "assistant", "text": "Nice to meet you, Ashwin."},
        ]
        with patch.object(
            openai_cfg, "stream_chat", return_value=iter(["Your name is Ashwin."])
        ) as mock_stream:
            out = "".join(
                brain.stream_reply("What is my name?", lang="en", detail=False, history=history)
            )
            self.assertEqual(out, "Your name is Ashwin.")
            passed_query = mock_stream.call_args.kwargs["query"]
            self.assertEqual(
                passed_query,
                [
                    {"role": "user", "content": "My name is Ashwin"},
                    {"role": "assistant", "content": "Nice to meet you, Ashwin."},
                    {"role": "user", "content": "What is my name?"},
                ],
            )

    def test_brain_and_ollama_stream(self):
        ollama = OllamaProvider()
        openai = OpenAIProvider(api_key="")
        mgr = ProviderManager(
            ollama=ollama,
            openai=openai,
            preferred_provider="ollama",
            enable_ollama_fallback=True,
            persist=False,
        )
        brain = SpideyBrain(mgr)

        fake_health = {"connected": True, "models": ["qwen3:4b"], "has_model": True, "model": "qwen3:4b"}
        with (
            patch.object(ollama, "check_health", return_value=fake_health),
            patch.object(ollama, "stream_chat", return_value=iter(["Hello ", "Ashwin!"])),
        ):
            st = mgr.get_status()
            self.assertEqual(st["provider"], "Ollama")
            self.assertEqual(st["model"], "qwen3:4b")
            self.assertTrue(st["connected"])
            self.assertEqual(brain.reply("Who are you?"), "Hello Ashwin!")
            self.assertIn("Local time is", brain.reply("what time is it"))

    def test_openai_failure_fallback_and_friendly_errors(self):
        ollama = OllamaProvider()
        openai_cfg = OpenAIProvider(api_key="sk-secret-1234567890")
        mgr = ProviderManager(
            ollama=ollama, openai=openai_cfg, preferred_provider="openai", persist=False
        )
        brain = SpideyBrain(mgr)

        online_ollama = {
            "connected": True,
            "models": ["qwen3:4b"],
            "has_model": True,
            "model": "qwen3:4b",
        }
        offline_ollama = {"connected": False, "models": [], "has_model": False, "model": "qwen3:4b"}

        # Default (fallback disabled): OpenAI fails -> friendly cloud error, Ollama NOT contacted
        mgr_no_fb = ProviderManager(
            ollama=ollama, openai=openai_cfg, enable_ollama_fallback=False, persist=False
        )
        brain_no_fb = SpideyBrain(mgr_no_fb)
        with (
            patch.object(openai_cfg, "stream_chat", side_effect=OpenAIError("API error 500")),
            patch.object(
                ollama, "check_health", side_effect=AssertionError("Ollama must not be contacted")
            ),
            self.assertLogs("spidey.ai", level="WARNING") as logs,
        ):
            out = "".join(brain_no_fb.stream_reply("AI vs human who will win?"))
            self.assertEqual(out, FRIENDLY_UNAVAILABLE)
            self.assertTrue(any("OpenAI request failed" in m for m in logs.output))

        # With fallback enabled: OpenAI fails at runtime -> falls back to Ollama when available
        mgr = ProviderManager(
            ollama=ollama, openai=openai_cfg, enable_ollama_fallback=True, persist=False
        )
        brain = SpideyBrain(mgr)
        with (
            patch.object(
                openai_cfg,
                "stream_chat",
                side_effect=OpenAIError("API error 429 Bearer sk-secret-1234567890"),
            ),
            patch.object(ollama, "check_health", return_value=online_ollama),
            patch.object(ollama, "stream_chat", return_value=iter(["Fallback ", "answer."])),
        ):
            out = "".join(brain.stream_reply("AI vs human who will win?"))
            self.assertEqual(out, "Fallback answer.")

        # OpenAI fails and Ollama is unavailable -> friendly message, no raw 127.0.0.1 or secret leaked
        with (
            patch.object(openai_cfg, "stream_chat", side_effect=OpenAIError("API error 500")),
            patch.object(ollama, "check_health", return_value=offline_ollama),
            self.assertLogs("spidey.ai", level="WARNING") as logs,
        ):
            out = "".join(brain.stream_reply("AI vs human who will win?"))
            self.assertEqual(out, FRIENDLY_UNAVAILABLE)
            self.assertNotIn("127.0.0.1", out)
            self.assertNotIn("sk-secret", out)
            self.assertTrue(any("OpenAI request failed" in m for m in logs.output))

        # Ollama primary fails -> friendly message, never raw 127.0.0.1:11434
        mgr_ol = ProviderManager(
            ollama=ollama,
            openai=OpenAIProvider(api_key=""),
            preferred_provider="ollama",
            enable_ollama_fallback=True,
            persist=False,
        )
        brain_ol = SpideyBrain(mgr_ol)
        with (
            patch.object(ollama, "check_health", return_value=online_ollama),
            patch.object(
                ollama,
                "stream_chat",
                side_effect=OllamaError("Ollama local service is unavailable on 127.0.0.1:11434."),
            ),
            self.assertLogs("spidey.ai", level="WARNING") as logs,
        ):
            out = "".join(brain_ol.stream_reply("AI vs human who will win?"))
            self.assertIn("Local Ollama service is unavailable", out)
            self.assertNotIn("127.0.0.1:11434", out)
            self.assertTrue(any("127.0.0.1:11434" in m for m in logs.output))

    def test_hybrid_provider_lifecycle_and_headers(self):
        ollama = OllamaProvider(default_model="qwen3:4b")
        openai_cfg = OpenAIProvider(api_key="sk-test", default_model="gpt-4o-mini")
        mgr = ProviderManager(
            ollama=ollama, openai=openai_cfg, enable_ollama_fallback=True, persist=False
        )
        brain = SpideyBrain(mgr)

        online_ollama = {
            "connected": True,
            "models": ["qwen3:4b"],
            "has_model": True,
            "model": "qwen3:4b",
        }
        offline_ollama = {"connected": False, "models": [], "has_model": False, "model": "qwen3:4b"}

        # 1. OpenAI available -> uses OpenAI; Ollama not contacted
        with (
            patch.object(openai_cfg, "stream_chat", return_value=iter(["Cloud reply."])),
            patch.object(
                ollama, "check_health", side_effect=AssertionError("Ollama must not be contacted")
            ),
        ):
            out = "".join(brain.stream_reply("Hi there"))
            self.assertEqual(out, "Cloud reply.")
            self.assertEqual(brain.last_provider, "OpenAI")
            self.assertEqual(brain.last_model, "gpt-4o-mini")

        # 2. OpenAI credits exhausted -> falls back to Ollama (qwen3:4b)
        with (
            patch.object(
                openai_cfg, "stream_chat", side_effect=OpenAIError("You have no credits remaining.")
            ),
            patch.object(ollama, "check_health", return_value=online_ollama),
            patch.object(ollama, "stream_chat", return_value=iter(["IPL is a T20 cricket league."])),
        ):
            out = "".join(brain.stream_reply("Tell about IPL"))
            self.assertEqual(out, "IPL is a T20 cricket league.")
            self.assertEqual(brain.last_provider, "Ollama")
            self.assertEqual(brain.last_model, "qwen3:4b")

        # 3. OpenAI network unavailable -> falls back to Ollama
        with (
            patch.object(
                openai_cfg, "stream_chat", side_effect=OpenAIError("Could not read the API stream.")
            ),
            patch.object(ollama, "check_health", return_value=online_ollama),
            patch.object(ollama, "stream_chat", return_value=iter(["Local fallback ok."])),
        ):
            out = "".join(brain.stream_reply("What is Python?"))
            self.assertEqual(out, "Local fallback ok.")
            self.assertEqual(brain.last_provider, "Ollama")

        # 4 & 5. Both OpenAI and Ollama unavailable -> friendly message
        with (
            patch.object(openai_cfg, "stream_chat", side_effect=OpenAIError("Service unavailable")),
            patch.object(ollama, "check_health", return_value=offline_ollama),
        ):
            out = "".join(brain.stream_reply("What is Python?"))
            self.assertEqual(out, FRIENDLY_UNAVAILABLE)
            self.assertEqual(brain.last_provider, "Unavailable")

        # 6. Recovery to OpenAI when it becomes available again on next request
        with (
            patch.object(openai_cfg, "stream_chat", return_value=iter(["OpenAI recovered!"])),
            patch.object(
                ollama, "check_health", side_effect=AssertionError("Ollama must not be contacted")
            ),
        ):
            out = "".join(brain.stream_reply("What is AI?"))
            self.assertEqual(out, "OpenAI recovered!")
            self.assertEqual(brain.last_provider, "OpenAI")
            self.assertEqual(brain.last_model, "gpt-4o-mini")

    def test_gemini_provider_persistence_and_connection_tests(self):
        # Persistence across restarts & masked keys
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "spidey_config.json"
            gem = GeminiProvider(api_key="AQ.test-secret-1234", default_model="gemini-3.5-flash")
            oai = OpenAIProvider(api_key="sk-secret-5678", default_model="gpt-4o-mini")
            ol = OllamaProvider(default_model="qwen3:4b")

            mgr1 = ProviderManager(ollama=ol, openai=oai, gemini=gem, config_path=cfg_path, persist=True)
            st1 = mgr1.set_provider(
                provider="gemini",
                model="gemini-3.5-flash-lite",
                auto_fallback=True,
                fallback_provider="ollama",
            )
            self.assertEqual(st1["provider"], "Gemini")
            self.assertEqual(st1["model"], "gemini-3.5-flash-lite")
            self.assertEqual(st1["masked_keys"]["gemini"], "AQ.t...1234")
            self.assertNotIn("AQ.test-secret-1234", cfg_path.read_text(encoding="utf-8"))

            # New manager instance loads persisted selection
            mgr2 = ProviderManager(ollama=ol, openai=oai, gemini=gem, config_path=cfg_path, persist=True)
            st2 = mgr2.get_status(skip_ollama_if_openai=True)
            self.assertEqual(st2["provider"], "Gemini")
            self.assertEqual(st2["model"], "gemini-3.5-flash-lite")
            self.assertTrue(st2["auto_fallback"])

            # Brain streams via Gemini
            brain = SpideyBrain(mgr2)
            with patch.object(gem, "stream_chat", return_value=iter(["Gemini ", "works!"])):
                out = "".join(brain.stream_reply("What is Python?"))
                self.assertEqual(out, "Gemini works!")
                self.assertEqual(brain.last_provider, "Gemini")
                self.assertEqual(brain.last_model, "gemini-3.5-flash-lite")

            # Connection tests for Gemini, OpenAI, and Ollama
            with patch.object(
                gem,
                "test_connection",
                return_value={"ok": True, "status": "Connected", "model": "gemini-3.5-flash-lite"},
            ):
                res = mgr2.test_provider("gemini")
                self.assertTrue(res["ok"])
                self.assertEqual(res["status"], "Connected")

            with patch.object(
                oai,
                "test_connection",
                return_value={
                    "ok": False,
                    "status": "Quota exceeded",
                    "model": "gpt-4o-mini",
                    "error": "HTTP 429",
                },
            ):
                res = mgr2.test_provider("openai")
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], "Quota exceeded")

            with patch.object(
                ol,
                "check_health",
                return_value={"connected": False, "models": [], "has_model": False, "model": "qwen3:4b"},
            ):
                res = mgr2.test_provider("ollama")
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], "Service unavailable")

            with patch.object(
                ol,
                "check_health",
                return_value={
                    "connected": True,
                    "models": ["llama3:8b"],
                    "has_model": False,
                    "model": "qwen3:4b",
                },
            ):
                res = mgr2.test_provider("ollama", "qwen3:4b")
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], "Model unavailable")

    def test_gemini_auth_and_env_loading(self):
        import os as _os
        import tempfile

        from ai.env_loader import clean_env_value, load_dotenv_file
        from ai.gemini_provider import GeminiProvider, _classify_gemini_exception

        # 1. Clean whitespace & accidental quotes
        self.assertEqual(clean_env_value('  "AIzaSyTest123"  '), "AIzaSyTest123")
        self.assertEqual(clean_env_value(" 'AQ.TestToken456' "), "AQ.TestToken456")

        # 2. .env loader overrides empty stale env values & ignores comments
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "# comment\n"
                'SPIDEY_TEST_KEY = "AIzaSyEnvKey123456"\n'
                "SPIDEY_TEST_MODEL='gemini-3.5-flash-lite'\n",
                encoding="utf8",
            )
            with patch.dict(_os.environ, {"SPIDEY_TEST_KEY": ""}, clear=False):
                load_dotenv_file(env_file)
                self.assertEqual(_os.environ["SPIDEY_TEST_KEY"], "AIzaSyEnvKey123456")
                self.assertEqual(_os.environ["SPIDEY_TEST_MODEL"], "gemini-3.5-flash-lite")
                _os.environ.pop("SPIDEY_TEST_KEY", None)
                _os.environ.pop("SPIDEY_TEST_MODEL", None)

        # 3. Missing key diagnostic
        p_missing = GeminiProvider(api_key="   ")
        self.assertFalse(p_missing.is_configured())
        diag_missing = p_missing.diagnose_auth()
        self.assertFalse(diag_missing["ok"])
        self.assertEqual(diag_missing["http_status"], 401)
        self.assertEqual(diag_missing["google_error_code"], "MISSING_API_KEY")

        # 4. Distinct classification of 401, 403, 429, 400 (API_KEY_INVALID vs Bad request)
        e401 = _classify_gemini_exception(
            RuntimeError("401 UNAUTHENTICATED: bad token AIzaSySecret1234567890")
        )
        self.assertEqual(e401.http_status, 401)
        self.assertEqual(e401.status_code, "Authentication failed")

        e403 = _classify_gemini_exception(RuntimeError("403 PERMISSION_DENIED: API key restricted"))
        self.assertEqual(e403.http_status, 403)
        self.assertEqual(e403.status_code, "Permission denied")

        e429 = _classify_gemini_exception(RuntimeError("429 RESOURCE_EXHAUSTED: Quota exceeded"))
        self.assertEqual(e429.http_status, 429)
        self.assertEqual(e429.status_code, "Quota exceeded")

        e400_key = _classify_gemini_exception(RuntimeError("400 INVALID_ARGUMENT: API_KEY_INVALID"))
        self.assertEqual(e400_key.http_status, 400)
        self.assertEqual(e400_key.status_code, "Authentication failed")

        e400_bad = _classify_gemini_exception(
            RuntimeError("400 INVALID_ARGUMENT: unsupported parameter")
        )
        self.assertEqual(e400_bad.http_status, 400)
        self.assertEqual(e400_bad.status_code, "Bad request")

        # 5. Safe diagnostic redacts key and passes api_key to google.genai.Client
        p_valid = GeminiProvider(api_key=' "AIzaSyFakeKeyForTest12345" ')
        self.assertEqual(p_valid.api_key, "AIzaSyFakeKeyForTest12345")
        with patch("google.genai.Client") as client_cls:
            mock_client = MagicMock()
            mock_client.models.generate_content.side_effect = RuntimeError(
                "401 UNAUTHENTICATED key=AIzaSyFakeKeyForTest12345"
            )
            client_cls.return_value = mock_client
            diag = p_valid.diagnose_auth()
            client_cls.assert_called_once_with(api_key="AIzaSyFakeKeyForTest12345")
            self.assertFalse(diag["ok"])
            self.assertEqual(diag["http_status"], 401)
            self.assertNotIn("AIzaSyFakeKeyForTest12345", str(diag))
