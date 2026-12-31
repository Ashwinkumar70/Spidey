"""Build a separate dashboard instance with temporary state for each test module."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


def isolated_dashboard():
    root = Path(unittest.enterModuleContext(tempfile.TemporaryDirectory()))
    unittest.enterModuleContext(
        patch.dict(os.environ, {"GEMINI_API_KEY": "", "OPENAI_API_KEY": "", "NVIDIA_API_KEY": ""})
    )
    unittest.enterModuleContext(patch("ai.env_loader.DEFAULT_ENV_PATH", root / ".env"))
    unittest.enterModuleContext(patch("ai.config_store.DEFAULT_CONFIG_PATH", root / "config.json"))
    unittest.enterModuleContext(patch("ai.personalization.DEFAULT_STORE_PATH", root / "profile.json"))
    unittest.enterModuleContext(patch("voice.config.DEFAULT_VOICE_CONFIG_PATH", root / "voice.json"))
    unittest.enterModuleContext(patch("voice.agent.DEFAULT_VOICE_HISTORY_PATH", root / "history.json"))
    unittest.enterModuleContext(patch("windows_agent.audit_logger.DEFAULT_AUDIT_LOG_PATH", root / "audit.jsonl"))
    unittest.enterModuleContext(patch("windows_agent.executor.SETTINGS_PATH", root / "controls.json"))
    spec = importlib.util.spec_from_file_location("test_dashboard", ROOT / "assistant.py")
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    app.ORCHESTRATOR.journal.path = root / "tasks.db"
    return app
