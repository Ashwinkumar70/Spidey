"""Windows waveform smoke test. Stop the standalone listener first. Use --live for acoustic input."""

import io
import sys
import tempfile
import threading
import time
from collections import defaultdict
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import numpy as np
from faster_whisper.audio import decode_audio

from spidey_voice import build_shared_brain
from voice.agent import VoiceAgentStateMachine
from voice.floating_orb import FloatingOrbUI
from voice.neural import wav_bytes
from voice.startup import SingleInstanceLock


def main():
    lock = SingleInstanceLock()
    if not lock.acquire():
        raise SystemExit("Stop Spidey Voice before testing.")
    live = "--live" in sys.argv
    voice = "piper:ryan" if "--ryan" in sys.argv else ""
    clips = [
        wav_bytes(s, voice_id=voice, rate=160 if voice else 175)
        for s in ("Hey Spidey.", "What time is it?")
    ]
    samples = [np.pad(decode_audio(io.BytesIO(w)), (5120, 32000)) for w in clips]
    started = time.monotonic()
    heights = defaultdict(list)
    states = []
    done = threading.Event()

    class Input:
        def __init__(self, **kwargs):
            self.i = 0
            self.audio = samples[1 if agent.state == "LISTENING" else 0]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, n):
            time.sleep(n / 16000)
            frame = self.audio[self.i : self.i + n]
            self.i += n
            return np.pad(frame, (0, n - len(frame)))[:, None], False

    class Probe(FloatingOrbUI):
        def _start_tray(self):
            pass

        def _animate(self):
            super()._animate()
            c = self._canvas
            heights[self._last_mode].append(max(c.coords(b)[3] - c.coords(b)[1] for b in self._bars))
            if done.is_set() or time.monotonic() - started > 45:
                self._root.destroy()

    def play(idx):
        import sounddevice as sd

        sd.play(samples[idx], 16000, blocking=True)

    def state(name, detail):
        states.append(name)
        print(name, round(time.monotonic() - started, 2))
        ui.set_state(name)
        if live and name == "LISTENING":
            threading.Timer(0.45, play, args=(1,)).start()
        if name == "SLEEPING" and "LISTENING" in states:
            done.set()

    with tempfile.TemporaryDirectory() as folder:
        agent = VoiceAgentStateMachine(
            brain=build_shared_brain(), on_state_change=state, history_path=Path(folder) / "test.json"
        )
        ui = Probe(
            lambda: None,
            agent.interrupt,
            lambda: False,
            lambda: None,
            audio_sources=(agent.mic, agent.tts),
        )
        respond = agent._respond

        def clock_only(text, lang, speak):
            if "time" in text.lower() and len(text) < 40:
                print("Clock question recognized")
                return respond("What time is it?", "en", speak)
            print("Unexpected transcript; skipping command")
            agent._set_state("SLEEPING")
            return {}

        agent._respond = clock_only
        feed = agent.wake_detector.feed_frame
        armed = threading.Event()

        def probe_wake(frame):
            if live and not armed.is_set():
                armed.set()
                threading.Timer(0.8, play, args=(0,)).start()
            detected, score, text = feed(frame)
            if text:
                print("Wake match score", round(score, 2))
            return detected, score, text

        agent.wake_detector.feed_frame = probe_wake
        source = nullcontext() if live else patch("sounddevice.InputStream", Input)
        with source:
            try:
                agent.start_background()
                if live:
                    threading.Timer(
                        18, lambda: done.set() if "WAKE_DETECTED" not in states else None
                    ).start()
                ui.run()
            finally:
                agent.stop_background()
                lock.release()
    for mode, values in heights.items():
        print(
            mode, len(values), "frames", min(values), max(values), "pixels", len(set(values)), "heights"
        )
    for mode in ("LISTENING", "SPEAKING"):
        values = heights[mode]
        assert values and max(values) > 6 and len(set(values)) >= 4, mode
        assert any(a > b for a, b in zip(values, values[1:])), mode
        assert any(a < b for a, b in zip(values, values[1:])), mode
    assert "WAKE_DETECTED" in states and done.is_set()
    print("PASS", "acoustic" if live else "direct input")


if __name__ == "__main__":
    main()
