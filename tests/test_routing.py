import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai.brain import SpideyBrain
from ai.gemini_provider import GeminiError, GeminiProvider
from ai.ollama_provider import OllamaProvider
from ai.provider_manager import ProviderManager
from tests.support import isolated_dashboard


def setUpModule():
    global app
    app = isolated_dashboard()


class RoutingTests(unittest.TestCase):
    def setUp(self):
        from ai.nvidia_provider import NvidiaProvider

        self.m = ProviderManager(
            ollama=OllamaProvider(),
            gemini=GeminiProvider(api_key="example"),
            nvidia=NvidiaProvider(api_key="example"),
            preferred_provider="auto",
            persist=False,
        )
        self.brain = SpideyBrain(self.m)

    def ask(self, text="Hello", **kw):
        return "".join(self.brain.stream_reply(text, web_search=False, **kw))

    def test_auto_selection(self):
        with (
            patch.object(self.m.gemini, "stream_chat", return_value=["fast"]),
            patch.object(self.m.nvidia, "stream_chat", return_value=["complex"]),
        ):
            self.assertEqual(self.ask(), "fast")
            self.assertEqual(self.ask("Debug a Python program", mode="fast"), "complex")
            self.assertEqual(self.brain.last_provider, "NVIDIA")
            self.assertEqual(self.ask("Debug my code", spoken=True), "fast")
            self.m.nvidia.api_key = ""
            self.assertEqual(self.ask("Debug my code"), "fast")

    def test_auto_benchmark_scores(self):
        from ai.model_scores import save_scores

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.m.score_path = root / "scores.json"
        self.m.persist = True
        for pid, times, passed in [
            ("gemini", [1, 2, 3, 2, 3], [1, 1, 1, 1, 0]),
            ("nvidia", [3, 1, 1, 4, 6], [1, 1, 1, 1, 1]),
            ("ollama", [8, 8, 8, 8, 8], [1, 1, 0, 0, 0]),
        ]:
            rows = list(zip(["math", "Tamil", "Tanglish", "plan", "logic"], times, passed))
            save_scores(self.m.score_path, pid, self.m._active_model_for(pid), rows)
        self.assertEqual(self.m.candidates(), ["nvidia", "gemini", "ollama"])
        self.assertEqual(self.m.candidates(True)[0], "nvidia")
        self.m.models["nvidia"] = "another-model"
        self.assertEqual(self.m.candidates(True)[0], "gemini")
        self.m.nvidia.api_key = ""
        self.assertEqual(self.m.candidates(), ["gemini", "ollama"])
        self.m.preferred_provider = "ollama"
        self.assertEqual(self.m.candidates(), ["ollama"])

    def test_fallback_chain_and_no_mixed_output(self):
        from ai.nvidia_provider import NvidiaError

        with (
            patch.object(
                self.m.gemini, "stream_chat", side_effect=GeminiError("quota", "Quota exceeded")
            ),
            patch.object(self.m.nvidia, "stream_chat", side_effect=NvidiaError("HTTP 429")),
            patch.object(
                self.m.ollama, "check_health", return_value={"connected": True, "models": ["qwen3:4b"]}
            ),
            patch.object(self.m.ollama, "stream_chat", return_value=["offline"]) as local,
        ):
            self.assertEqual(self.ask(), "offline")
            local.assert_called_once()
            self.assertEqual(self.brain.last_provider, "Ollama")

        def interrupted(**kw):
            yield "This is a partial reply.\n"
            raise NvidiaError("lost connection")

        with (
            patch.object(self.m.nvidia, "stream_chat", side_effect=interrupted),
            patch.object(self.m.gemini, "stream_chat") as gem,
        ):
            self.assertIn("partial reply", self.ask("Debug my code"))
            gem.assert_not_called()

    def test_nvidia_stream_and_errors(self):
        with patch("ai.nvidia_provider.httpx.stream") as send:
            response = send.return_value.__enter__.return_value
            response.status_code = 200
            response.iter_lines.return_value = [
                'data: {"choices":[{"delta":{"reasoning_content":"private"}}]}',
                'data: {"choices":[{"delta":{"content":"Hello"}}]}',
                "data: [DONE]",
            ]
            self.assertEqual(self.m.nvidia.chat(query="Hi", instructions="Be brief"), "Hello")
            response.status_code = 401
            result = self.m.test_provider("nvidia")
            self.assertFalse(result["ok"])
            self.assertNotIn("example", str(result))

    def test_auto_plan_and_persistence(self):
        from ai.nvidia_provider import NvidiaError
        from ai.task_planner import TaskPlanner

        planner = TaskPlanner(self.brain, app.ActionPlanner())
        with (
            patch.object(self.m.nvidia, "chat", side_effect=NvidiaError("timeout")),
            patch.object(self.m.gemini, "chat", return_value='{"steps":[{"tool":"battery"}]}'),
        ):
            req, _ = planner.propose("Agent: check battery", "chat")
            self.assertEqual(req.risk_level, "high")
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "config.json"
        mgr = ProviderManager(config_path=root)
        mgr.set_provider("nvidia", model="nvidia/custom")
        mgr.set_provider("auto")
        reloaded = ProviderManager(config_path=root)
        self.assertEqual(reloaded.preferred_provider, "auto")
        self.assertEqual(reloaded.models["nvidia"], "nvidia/custom")
