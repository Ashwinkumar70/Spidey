import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support import isolated_dashboard


def setUpModule():
    global app
    app = isolated_dashboard()


class AgentTests(unittest.TestCase):
    def media_directory(self):
        # The repository and Windows TEMP can both be inside protected AppData.
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.home())))
        self.executor.files.allowed_roots = [root]
        return root

    def test_local_media_after_music_search(self):
        root = self.media_directory()
        track = root / "Kurumugil.mp3"
        track.touch()
        (root / "Kurumugil remix.mp4").touch()
        with (
            patch(
                "agents.browser_agent.browser.run",
                return_value=(True, "Found.", {"first_title": "Kurumugil Video Song"}),
            ),
            patch("os.startfile", create=True) as opened,
        ):
            for source in ("chat", "voice"):
                self.agent.route("play the Kurumugil Video Song on youtube", source)
                self.assertIn(
                    "Kurumugil Video Song", self.agent.route("play the first video song", source)[1]
                )
                result = self.agent.route("play my copy", source)[2]
                self.assertTrue(result.ok)
                opened.assert_called_with(str(track))
            self.assertEqual(opened.call_count, 2)
            self.assertIsNone(self.agent.route("play my copy", "chat", "other")[0])
            self.brain.manager.gemini.chat.assert_not_called()

    def test_local_media_limits(self):
        root = self.media_directory()
        for file in ("demo.mp3", "demo.wav", "fake.mp3.exe"):
            (root / file).touch()
        with patch("os.startfile", create=True) as opened:
            for name in ("demo", "fake", "missing", "../demo", "https://example.org/demo.mp3"):
                self.assertFalse(self.agent.route("play my copy of " + name, "voice")[2].ok)
            opened.assert_not_called()
            self.assertTrue(self.agent.route("play demo.wav locally", "chat")[2].ok)
            opened.assert_called_once_with(str(root / "demo.wav"))

    def test_closed_chrome_window_recovers_once(self):
        from playwright.sync_api import Error

        from agents.browser_agent import BrowserAgent

        agent = BrowserAgent()
        self.addCleanup(agent.close)
        old, new = MagicMock(), MagicMock()
        agent.page = old
        old.is_closed.return_value = True
        old.bring_to_front.side_effect = Error("closed")
        with patch.object(agent, "_new_page", side_effect=[old, new]) as opening:
            self.assertIs(agent._focus_page(lambda _: None), new)
            self.assertEqual(opening.call_count, 2)
            new.bring_to_front.assert_called_once()
        with patch.object(agent, "_new_page", side_effect=Error("missing Chrome")) as opening:
            with self.assertRaises(Error):
                agent._focus_page(lambda _: None)
            opening.assert_called_once()

    def test_youtube_word_order(self):
        with patch("agents.browser_agent.browser.run", return_value=(True, "Found.", {})):
            for text in (
                "in youtube play the tamil song",
                "play the tamil song on youtube",
                "On YouTube, please play the tamil song",
            ):
                req, _, result = self.agent.route(text, "chat")
                self.assertEqual(req.action_name, "youtube_task")
                self.assertEqual(req.parameters["query"], "the tamil song")
                self.assertFalse(req.parameters["play"])
                self.assertTrue(result.ok)

    def setUp(self):
        from ai.orchestrator import Orchestrator
        from windows_agent.audit_logger import AuditLogger

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.executor = app.ActionExecutor(audit=AuditLogger(root / "audit.jsonl"))
        self.brain = MagicMock()
        self.brain.manager.preferred_provider = "gemini"
        self.agent = Orchestrator(self.brain, app.ActionPlanner(), self.executor, root / "tasks.db")

    def test_spoken_repairs(self):
        from ai.spoken_requests import APPLE_QUESTION, SONG_QUESTION, repair

        def plan(text):
            return self.agent._plan(text, "voice", ("voice", "s"), {})

        for q in [
            "Uh, can you, can you open the YouTube and play a song?",
            "YouTube open panni play a song",
            "open YouTube and play, play a song",
        ]:
            self.assertEqual(plan(q)[1], SONG_QUESTION)
        self.assertEqual(plan("Melody songs")[0].parameters["query"], "Melody songs")
        self.assertEqual(plan("Open Apple Music and play my playlist")[1], APPLE_QUESTION)
        for q in [
            "Melody Songs",
            "Apple Music la Melody Songs playlist play pannu",
            "Or Can You, Can You Open Apple Music and Play My Melody Songs Plot List?",
            "Open the Apple Music and play, have a playlist of Melody Songs, play the playlist.",
        ]:
            req, err = plan(q)
            self.assertIsNotNone(req, err)
            self.assertEqual(req.parameters, {"application": "Apple Music", "playlist": "Melody Songs"})
            self.assertEqual(req.risk_level, "high")
        self.assertEqual(plan("Uh, calculator open pannu")[0].action_name, "open_application")
        for q in [
            "Don't open Apple Music",
            "Please delete file abc",
            'open Notepad and type "uh, please"',
        ]:
            self.assertEqual(repair(q), q)

    def test_fast_routes(self):
        from ai.task_planner import youtube_intent

        self.assertIsNone(youtube_intent('open Notepad and type "YouTube"'))
        with patch("agents.browser_agent.browser.run", return_value=(True, "Playing.", {})) as run:
            for source in ("chat", "voice"):
                req, _, result = self.agent.route(
                    "Open Google Chrome and go to YouTube and search for Python and play the first result",
                    source,
                )
                self.assertTrue(result.ok)
                self.assertEqual(req.parameters, dict(query="Python", play=True, first=True))
            self.assertEqual(run.call_count, 2)
        self.brain.manager.gemini.chat.assert_not_called()
        self.assertEqual(len(self.agent.journal.recent()), 2)
        self.assertNotIn("Python", str(self.agent.journal.recent()))

    def test_followups(self):
        with patch("agents.browser_agent.browser.run", return_value=(True, "Found.", {})):
            self.assertIn("What", self.agent.route("Play a song on YouTube", "chat", "one")[1])
            self.assertIsNone(self.agent.route("Python", "chat", "two")[0])
            req = self.agent.route("Example Title", "chat", "one")[0]
            self.assertFalse(req.parameters["play"])
            self.assertIn("song playback", self.agent.route("play it", "chat", "one")[1])
            self.agent.route("Search YouTube for Python", "voice")
            req = self.agent.route("play it", "voice")[0]
            self.assertTrue(req.parameters["play"])
            self.assertEqual(req.parameters["query"], "Python")

    def test_music_followup_stays_local(self):
        with patch("agents.browser_agent.browser.run", return_value=(True, "Found.", {})) as run:
            for source in ("chat", "voice"):
                _, _, response = self.agent.route("play the Kurumugil Video Song on youtube", source)
                self.assertIn("song playback", response.message)
                for cmd in ("play the first video song", "Play the first song.", "please play it"):
                    req, message, result = self.agent.route(cmd, source)
                    self.assertIsNone(req)
                    self.assertIsNone(result)
                    self.assertIn("song playback", message)
                self.assertIn(
                    "recent YouTube", self.agent.route("play the first video song", source, "other")[1]
                )
            self.assertEqual(run.call_count, 2)
            self.brain.manager.gemini.chat.assert_not_called()

    def test_video_followup_first_result(self):
        with patch("agents.browser_agent.browser.run", return_value=(True, "Found.", {})):
            self.agent.route("Search YouTube for Python", "chat")
            req = self.agent.route("Could you play the first video?", "chat")[0]
            self.assertEqual(req.parameters, dict(query="Python", play=True, first=True))

    def test_home_and_emergency_stop(self):
        with patch("agents.browser_agent.browser.run", return_value=(True, "Open", {})) as run:
            req, _, result = self.agent.route("Open Google Chrome and go to YouTube", "chat")
            self.assertTrue(result.ok)
            self.assertEqual(req.action_name, "youtube_home")
            self.executor.permissions.set_emergency_stop(True)
            self.assertEqual(self.agent.route("Play Python on YouTube", "voice")[2].status, "blocked")
            run.assert_called_once()

    def test_confirmed_plan_execution(self):
        self.brain.manager.gemini.chat.return_value = (
            '{"steps":[{"tool":"battery"},{"tool":"system_info"}]}'
        )
        req, _, result = self.agent.route("Agent: check battery and system", "chat")
        with (
            patch.object(self.executor.system, "get_battery", return_value=(True, "Charged.", {})),
            patch.object(self.executor.system, "get_system_info", return_value=(True, "Windows.", {})),
        ):
            result = self.agent.confirm(req.action_id, req.parameters, "gemini", "chat")
            self.assertEqual(result.message, "Charged. Windows.")
            self.assertIn("completed", self.agent.journal.recent()[0])

    def test_confirmation_and_invalid_model_output(self):
        engine = self.brain.manager.gemini
        engine.chat.return_value = '{"steps":[{"tool":"battery"},{"tool":"system_info"}]}'
        with patch.object(self.executor, "_dispatch", return_value=(True, "Done", {})) as dispatch:
            req, _, result = self.agent.route("Agent: check battery and system", "chat")
            self.assertEqual(result.status, "awaiting_confirmation")
            self.assertIn("get_battery", result.message)
            dispatch.assert_not_called()
            self.assertTrue(self.executor.confirm_and_execute(req.action_id, req.parameters).ok)
            self.assertFalse(self.executor.confirm_and_execute(req.action_id, req.parameters).ok)
            dispatch.assert_called_once()
        for raw in [
            "bad",
            '{"steps":[{"tool":"shell","value":"cmd"}]}',
            '{"steps":[{"tool":"battery","extra":true}]}',
        ]:
            engine.chat.return_value = raw
            self.assertIsNone(self.agent.route("Agent: check battery", "chat")[0])

    def test_cancel_browser(self):
        def run(plan, stopped, progress):
            progress("searching")
            self.assertEqual(self.agent.status("id", True)["stage"], "searching")
            self.assertTrue(stopped())
            return False, "Stopped", {}

        with patch("agents.browser_agent.browser.run", side_effect=run):
            result = self.agent.route("search YouTube for Python", "chat", token="id")[2]
            self.assertFalse(result.ok)
            self.assertFalse(self.agent.status("id")["running"])

    def test_video_selection(self):
        from agents.browser_agent import rank_results

        base = "https://www.youtube.com/watch?v="
        rows = [
            {"href": "https://example.org/watch?v=01234567890", "title": "Python tutorial"},
            {"href": base + "01234567890", "title": "Python basics"},
            {"href": base + "01234567891", "title": "Python tutorial"},
        ]
        self.assertEqual(rank_results("python tutorial", rows)[0][1], "Python tutorial")
        self.assertEqual(rank_results("python tutorial", rows, first=True)[0][1], "Python basics")
