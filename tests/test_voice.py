import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from ai.brain import SpideyBrain
from ai.gemini_provider import GeminiProvider
from ai.ollama_provider import OllamaProvider
from ai.openai_provider import OpenAIProvider
from ai.provider_manager import ProviderManager
from tests.support import isolated_dashboard


def setUpModule():
    global app
    app = isolated_dashboard()


class VoiceTests(unittest.TestCase):
    def test_tamil_and_tanglish_search(self):
        from ai.task_planner import youtube_intent

        for q in (
            "YouTube la Kurumugil Video Song search pannu.",
            "Kurumugil Video Song YouTube la search pannunga",
            "YouTube-la Kurumugil Video Song thedu",
        ):
            self.assertEqual(youtube_intent(q), ("Kurumugil Video Song", False, True))
        self.assertEqual(youtube_intent("யூடியூபில் குறுமுகில் பாடல் தேடு"), ("குறுமுகில் பாடல்", False, True))
        self.assertEqual(youtube_intent("யூடியூபில் சென்னை மழை தேடுங்கள்"), ("சென்னை மழை", False, False))
        self.assertIsNone(youtube_intent("வணக்கம்"))

    def test_voice_name_corrections(self):
        from types import SimpleNamespace

        from voice.stt_engine import FasterWhisperSTT, _tamil_names

        engine = FasterWhisperSTT()
        engine.names = "Kurumugil, குறுமுகில்"
        model = MagicMock()
        model.transcribe.return_value = (
            [SimpleNamespace(text="Search YouTube for Kurumugil video song")],
            None,
        )
        original = "Search YouTube for Corovila video song"
        self.assertEqual(
            engine._search_pass(model, None, original, "en"), "Search YouTube for Kurumugil video song"
        )
        model.transcribe.return_value = ([SimpleNamespace(text="Play Kurumugil on YouTube")], None)
        self.assertEqual(engine._search_pass(model, None, original, "en"), original)
        model.reset_mock()
        for command in ("Cancel", "Confirm action", "Open Calculator", "Play a tutorial on YouTube"):
            self.assertEqual(engine._search_pass(model, None, command, "en"), command)
        model.transcribe.assert_not_called()
        self.assertEqual(_tamil_names("குறுமுக்கில் பாடல்", ["குறுமுகில்"]), "குறுமுகில் பாடல்")
        self.assertEqual(_tamil_names("குறுமுக்கில்", ["குறுமுகில்", "குறுமுக்குள்"]), "குறுமுக்கில்")

    def test_voice_names_saved_locally(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = app.VoiceConfigStore(root / "voice.json")
        store.update({"stt_names": "Kurumugil, குறுமுகில், Kurumugil"})
        self.assertEqual(
            app.VoiceConfigStore(root / "voice.json").get()["stt_names"], "Kurumugil, குறுமுகில்"
        )

    def test_wake_retry_cannot_supply_command(self):
        from types import SimpleNamespace

        import numpy as np

        from voice.stt_engine import FasterWhisperSTT
        from voice.wake_word import wake_command

        engine = FasterWhisperSTT()
        model = MagicMock()
        with patch.object(engine, "_ensure_model", return_value=model):
            for retry, expected in [
                ("Hey Spidey!", "Hey Spidey!"),
                ("Hey Spidey, open Chrome", "He's Spidey."),
            ]:
                model.transcribe.side_effect = [
                    ([SimpleNamespace(text=line)], None) for line in ("He's Spidey.", retry)
                ]
                text = engine.quick_wake_transcribe(np.ones(16000, dtype=np.float32))
                self.assertEqual(text, expected)
                self.assertEqual(wake_command(text), "")

    def test_wake_requires_invocation(self):
        from voice.wake_word import score_wake_transcript, wake_command

        for transcript in (
            "I said Hey Spidey open Chrome",
            "Hey Siri, launch Word",
            "They Spidey open Chrome",
        ):
            self.assertLess(score_wake_transcript(transcript), 0.72)
            self.assertEqual(wake_command(transcript), "")
        self.assertEqual(wake_command("Hey, Spidey! Open Notepad."), "Open Notepad.")
        self.assertEqual(wake_command("Hey Spider, launch Word"), "")

    def test_wake_waits_for_complete_speech(self):
        import numpy as np

        from voice.wake_word import HybridWakeWordDetector

        transcribe = MagicMock(return_value="Hey Spidey, check battery")
        detector = HybridWakeWordDetector(transcribe_fn=transcribe, silence_s=0.72)
        speech = np.full(1280, 0.1, dtype=np.float32)
        quiet = np.zeros_like(speech)
        for frame in [speech] * 20 + [quiet] * 6 + [speech] * 18 + [quiet] * 8:
            self.assertFalse(detector.feed_frame(frame)[0])
        transcribe.assert_not_called()
        self.assertTrue(detector.feed_frame(quiet)[0])
        self.assertEqual(transcribe.call_args.args[0].size, 53 * 1280)
        for frame in [speech] * 8 + [quiet] * 10:
            self.assertFalse(detector.feed_frame(frame)[0])
        transcribe.assert_called_once()

    def test_wake_discards_truncated_recordings(self):
        import numpy as np

        from voice.wake_word import HybridWakeWordDetector

        transcribe = MagicMock(return_value="Hey Spidey, open Chrome")
        detector = HybridWakeWordDetector(transcribe_fn=transcribe)
        for frame in [np.ones(1280)] * 160 + [np.zeros(1280)] * 12:
            self.assertFalse(detector.feed_frame(frame)[0])
        transcribe.assert_not_called()

    def test_voice_follow_up(self):
        import numpy as np

        from voice.agent import VoiceAgentStateMachine
        from voice.config import VoiceConfigStore
        from windows_agent.executor import ActionExecutor
        from windows_agent.file_manager import FileManager

        with tempfile.TemporaryDirectory(dir=Path.home()) as folder:
            root = Path(folder)
            downloads = root / "Downloads"
            downloads.mkdir()
            mic, stt, tts = MagicMock(), MagicMock(), MagicMock()
            mic.is_muted.return_value = False
            mic.capture_utterance.return_value = np.ones(16000)
            tts.speak_blocking.return_value = True
            executor = ActionExecutor(files=FileManager([downloads]), audit=MagicMock())
            agent = VoiceAgentStateMachine(
                mic=mic,
                stt=stt,
                tts=tts,
                config_store=VoiceConfigStore(root / "voice.json"),
                action_executor=executor,
                history_path=root / "history.json",
            )
            for answer, success in [
                ("cancel", False),
                ("do not confirm action", False),
                ("Confirm action.", True),
            ]:
                stt.transcribe.return_value = MagicMock(ok=True, text=answer)
                out = agent._handle_text_command("Create a folder called Project in Downloads")
                self.assertEqual(out["ok"], success)
                self.assertEqual((downloads / "Project").is_dir(), success)
            self.assertFalse(executor.files.delete_file("Downloads")[0])

    def test_neural_voice_wav(self):
        from voice.neural import wav_bytes

        with patch("voice.neural.synthesize", return_value=iter([(22050, b"\0\1" * 400)])):
            sound = wav_bytes("Test")
            self.assertEqual(sound[:4], b"RIFF")
            self.assertEqual(sound[8:12], b"WAVE")

    def test_voice_settings_refresh(self):
        from voice.agent import VoiceAgentStateMachine
        from voice.config import VoiceConfigStore

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "voice.json"
            dashboard = VoiceConfigStore(path)
            listener = VoiceConfigStore(path)
            agent = VoiceAgentStateMachine(
                config_store=listener,
                mic=MagicMock(),
                tts=MagicMock(),
                stt=MagicMock(),
                wake_detector=MagicMock(),
                action_executor=MagicMock(),
            )
            dashboard.update({"muted": True, "mic_device": 3, "tts_rate": 200})
            self.assertTrue(agent._refresh_config())
            agent.mic.set_muted.assert_called_with(True)
            agent.mic.set_device.assert_called_with(3)
            self.assertEqual(agent.tts.configure.call_args.kwargs["rate"], 200)
            self.assertFalse(agent._refresh_config())
            dashboard.update({"muted": False})
            self.assertTrue(agent._refresh_config())
            agent.mic.set_muted.assert_called_with(False)

    def test_voice_agent_stage1(self):
        import tempfile

        import numpy as np

        from ai.personalization import PersonalizationStore
        from voice.agent import VoiceAgentStateMachine
        from voice.config import VoiceConfigStore
        from voice.mic_manager import MicrophoneError, MicrophoneManager
        from voice.startup import SingleInstanceLock, WindowsStartupManager
        from voice.stt_engine import TranscriptionResult
        from voice.tts_engine import LocalTTSEngine
        from voice.wake_word import HeySpideyWakeDetector, score_wake_transcript

        # 1. Wake-word true & false activation scoring
        self.assertEqual(score_wake_transcript("Hey Spidey"), 1.0)
        self.assertGreaterEqual(score_wake_transcript("hey spidy"), 0.72)
        self.assertLess(score_wake_transcript("hey siri what time is it"), 0.72)
        self.assertEqual(score_wake_transcript(""), 0.0)

        det = HeySpideyWakeDetector(threshold=0.72, rms_gate=0.01, cooldown_s=2.0)
        det.set_transcribe_fn(lambda _a: "Hey Spidey")
        loud = np.full(1280, 0.05, dtype=np.float32)
        silent = np.zeros(1280, dtype=np.float32)
        for _ in range(4):
            det.feed_frame(loud)
        detected, score, _ = det.feed_frame(silent)
        self.assertTrue(detected)
        self.assertGreaterEqual(score, 0.72)
        # Duplicate activation within cooldown is prevented
        for _ in range(4):
            det.feed_frame(loud)
        dup_det, _, _ = det.feed_frame(silent)
        self.assertFalse(dup_det)

        # 2. Missing microphone handling
        mic = MicrophoneManager()
        with patch.object(mic, "list_input_devices", return_value=[]):
            self.assertFalse(mic.has_microphone())
            with self.assertRaises(MicrophoneError):
                mic.capture_utterance(timeout_s=0.2)

        # 3. VoiceAgentStateMachine: STT (English/Tamil/Empty), AI routing, TTS, Interruption, Personalization
        with tempfile.TemporaryDirectory() as tmpdir:
            vc = VoiceConfigStore(config_path=Path(tmpdir) / "vc.json")
            ps = PersonalizationStore(store_path=Path(tmpdir) / "prof.json")
            gem = GeminiProvider(api_key="AIza-test", default_model="gemini-3.5-flash-lite")
            ol = OllamaProvider()
            mgr = ProviderManager(
                openai=OpenAIProvider(api_key=""),
                gemini=gem,
                ollama=ol,
                preferred_provider="gemini",
                persist=False,
            )
            brain = SpideyBrain(manager=mgr, personalization=ps)

            fake_stt = MagicMock()
            fake_tts = MagicMock(spec=LocalTTSEngine)
            states = []
            agent = VoiceAgentStateMachine(
                brain=brain,
                config_store=vc,
                mic=mic,
                stt=fake_stt,
                tts=fake_tts,
                history_path=Path(tmpdir) / "vh.json",
                on_state_change=lambda st, _d: states.append(st),
            )

            # Empty transcription returns cleanly to SLEEPING
            fake_stt.transcribe.return_value = TranscriptionResult(
                ok=False, text="", error="No speech recognized."
            )
            res_empty = agent.handle_spoken_audio(loud, speak_response=True)
            self.assertFalse(res_empty["ok"])
            self.assertTrue(res_empty["follow_up"])
            fake_tts.speak_blocking.assert_called_once_with("I missed that. Could you say it again?")
            fake_tts.reset_mock()
            self.assertEqual(agent.state, "SLEEPING")

            # English transcription -> Gemini + Personalization + TTS
            fake_stt.transcribe.return_value = TranscriptionResult(
                ok=True, text="Tell about me", language="en"
            )
            with patch.object(gem, "stream_chat", return_value=iter(["You are Ashwin from KRCE."])):
                res_en = agent.handle_spoken_audio(loud, speak_response=True)
                self.assertTrue(res_en["ok"])
                self.assertEqual(res_en["provider"], "Gemini")
                fake_tts.speak_blocking.assert_called_once_with("You are Ashwin from KRCE.")
            self.assertIn("TRANSCRIBING", states)
            self.assertIn("THINKING", states)
            self.assertIn("SPEAKING", states)
            self.assertEqual(agent.state, "SLEEPING")

            # Tamil transcription -> Ollama explicit provider
            mgr.set_provider(provider="ollama")
            fake_stt.transcribe.return_value = TranscriptionResult(
                ok=True, text="செயற்கை நுண்ணறிவு என்றால் என்ன?", language="ta"
            )
            with patch.object(ol, "stream_chat", return_value=iter(["செயற்கை நுண்ணறிவு என்பது..."])):
                res_ta = agent.handle_spoken_audio(loud, speak_response=False)
                self.assertTrue(res_ta["ok"])
                self.assertEqual(res_ta["provider"], "Ollama")

            # TTS interruption & graceful shutdown
            agent.interrupt()
            fake_tts.interrupt.assert_called()
            agent.stop_background()
            fake_tts.shutdown.assert_called()

        # 4. WindowsStartupManager (mocked schtasks) & SingleInstanceLock
        calls = []
        scheduled = False

        def fake_runner(cmd, **_kw):
            nonlocal scheduled
            calls.append(cmd)
            if "/Create" in cmd:
                scheduled = True
            elif "/Delete" in cmd:
                scheduled = False
            m = MagicMock()
            m.returncode = int("/Query" in cmd and not scheduled)
            m.stdout = ""
            m.stderr = ""
            return m

        with patch("voice.startup.winreg", None):
            startup = WindowsStartupManager(runner=fake_runner)
            self.assertTrue(startup.enable()["ok"])
            self.assertIn("ONLOGON", " ".join(calls[-1]))
            self.assertTrue(startup.is_enabled())
            self.assertTrue(startup.disable()["ok"])
            self.assertFalse(startup.is_enabled())
            with patch.object(startup, "is_enabled", return_value=True):
                self.assertFalse(startup.disable()["ok"])

        import os as _os

        lock1 = SingleInstanceLock(name="Global\\SpideyUnitTestLock_" + str(_os.getpid()))
        self.assertTrue(lock1.acquire())
        lock2 = SingleInstanceLock(name=lock1.name)
        self.assertFalse(lock2.acquire())
        lock1.release()

    def test_openwakeword_integration(self):
        import tempfile

        import numpy as np

        from voice.config import VoiceConfigStore
        from voice.wake_word import HybridWakeWordDetector, float32_to_int16_pcm

        # 1. float32 -> int16 PCM conversion preserves 1280-sample 16kHz frame
        f32 = np.full(1280, 0.5, dtype=np.float32)
        pcm16 = float32_to_int16_pcm(f32)
        self.assertEqual(pcm16.dtype, np.int16)
        self.assertEqual(pcm16.shape, (1280,))

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            vc = VoiceConfigStore(config_path=tmp / "vc.json")
            updated = vc.update(
                {
                    "wake_engine": "auto",
                    "wake_model_path": str(tmp / "hey_spidey.onnx"),
                    "oww_threshold": 0.55,
                    "vad_threshold": 0.50,
                    "wake_fallback_enabled": True,
                    "wake_cooldown_s": 2.0,
                    "sample_rate": 16000,
                }
            )
            self.assertEqual(updated["wake_engine"], "auto")
            self.assertEqual(updated["sample_rate"], 16000)

            # 2. Missing model path -> falls back cleanly to whisper_vad
            whisper_calls = []
            det = HybridWakeWordDetector(
                engine="auto",
                model_path=str(tmp / "missing.onnx"),
                transcribe_fn=lambda _a: (whisper_calls.append(1), "Hey Spidey")[1],
            )
            self.assertEqual(det.active_engine_name, "whisper_vad")

            # 3. Silence never runs Whisper
            silent = np.zeros(1280, dtype=np.float32)
            for _ in range(20):
                d, _, _ = det.feed_frame(silent)
                self.assertFalse(d)
            self.assertEqual(len(whisper_calls), 0)

            # 4. Existing custom ONNX model -> uses openWakeWord primary, respects threshold & cooldown
            fake_onnx = tmp / "hey_spidey.onnx"
            fake_onnx.write_bytes(b"onnx")
            fake_oww = MagicMock()
            fake_oww.predict.side_effect = [
                {"hey_spidey": 0.12},  # background / similar phrase rejected
                {"hey_spidey": 0.88},  # "Hey Spidey" detected
            ]
            det_oww = HybridWakeWordDetector(
                engine="auto",
                model_path=str(fake_onnx),
                oww_threshold=0.55,
                cooldown_s=2.0,
                oww_model_factory=lambda **_kw: fake_oww,
            )
            self.assertEqual(det_oww.active_engine_name, "openwakeword")
            d1, s1, _ = det_oww.feed_frame(f32)
            self.assertFalse(d1)
            self.assertAlmostEqual(s1, 0.12, places=2)
            d2, s2, txt2 = det_oww.feed_frame(f32)
            self.assertTrue(d2)
            self.assertAlmostEqual(s2, 0.88, places=2)
            self.assertEqual(txt2, "hey spidey")
            # Cooldown prevents immediate duplicate trigger
            d3, _, _ = det_oww.feed_frame(f32)
            self.assertFalse(d3)

            # 5. Tamil language switches away from English-only OWW to whisper_vad fallback
            det_oww.configure(language="ta")
            self.assertEqual(det_oww.active_engine_name, "whisper_vad")

            # 6. Fallback disabled blocks whisper_vad when engine='openwakeword' and model missing
            det_nofb = HybridWakeWordDetector(
                engine="openwakeword",
                model_path=str(tmp / "missing.onnx"),
                fallback_enabled=False,
                transcribe_fn=lambda _a: (whisper_calls.append(1), "Hey Spidey")[1],
            )
            loud = np.full(1280, 0.05, dtype=np.float32)
            for _ in range(5):
                det_nofb.feed_frame(loud)
            d_nf, _, _ = det_nofb.feed_frame(silent)
            self.assertFalse(d_nf)
