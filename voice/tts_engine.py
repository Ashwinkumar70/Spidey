"""Dedicated local Windows Text-to-Speech service with queue and interruption support."""

import queue
import re
import threading
import time
import numpy as np
from . import neural
from typing import Any, Dict, List, Optional

try:
    import pyttsx3
except Exception:  # pragma: no cover
    pyttsx3 = None


def _clean_for_speech(text: str) -> str:
    s = str(text or '')
    s = re.sub(r'```[\s\S]*?```', ' code block omitted. ', s)
    s = re.sub(r'`([^`]+)`', r'\1', s)
    s = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', s)
    s = re.sub(r'[*_#>-]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


class LocalTTSEngine:
    """Thread-safe, interruptible local TTS using Windows SAPI5 (pyttsx3)."""

    def __init__(self, rate: int = 175, volume: float = 1.0, voice_id: str = ''):
        self.rate = rate
        self.volume = volume
        self.voice_id = voice_id
        self._queue: queue.Queue[Optional[str]] = queue.Queue()
        self._speaking = threading.Event()
        self.level = (0.0, 0.0)
        self._interrupted = threading.Event()
        self._engine_lock = threading.Lock()
        self._active_engine = None
        self._stop_worker = threading.Event()
        self._worker = threading.Thread(target=self._run_worker, daemon=True)
        self._worker.start()

    def list_voices(self) -> List[Dict[str, str]]:
        voices_local = neural.installed()
        if pyttsx3 is None:
            return voices_local
        try:
            eng = pyttsx3.init()
            voices = eng.getProperty('voices') or []
            out = [{'id': str(v.id), 'name': str(v.name)} for v in voices]
            try:
                eng.stop()
            except Exception:
                pass
            return voices_local + out
        except Exception:
            return voices_local

    def configure(self, rate: Optional[int] = None, volume: Optional[float] = None, voice_id: Optional[str] = None) -> None:
        if rate is not None:
            self.rate = max(100, min(280, int(rate)))
        if volume is not None:
            self.volume = max(0.1, min(1.0, float(volume)))
        if voice_id is not None:
            self.voice_id = str(voice_id)

    def is_speaking(self) -> bool:
        return self._speaking.is_set()

    def speak(self, text: str) -> None:
        clean = _clean_for_speech(text)
        if not clean:
            return
        self._interrupted.clear()
        self._queue.put(clean)

    def speak_blocking(self, text: str) -> bool:
        """Speak synchronously until finished or interrupted."""
        clean = _clean_for_speech(text)
        if not clean:
            return False
        self._interrupted.clear()
        return self._speak_now(clean)

    def interrupt(self) -> None:
        self._interrupted.set()
        self.level = (0.0, 0.0)
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        with self._engine_lock:
            if self._active_engine is not None:
                try:
                    self._active_engine.stop()
                except Exception:
                    pass
        self._speaking.clear()

    def shutdown(self) -> None:
        self.interrupt()
        self._stop_worker.set()
        self._queue.put(None)

    def test_speaker(self) -> Dict[str, Any]:
        ok = self.speak_blocking("Hi, I'm Spidey. What can I help you with?")
        return {'ok': ok, 'error': '' if ok else 'Audio playback failed.'}

    def _speak_now(self, clean_text: str) -> bool:
        if not self.voice_id or self.voice_id in neural.ENGLISH:
            played = False
            try:
                import sounddevice as sd
                self._speaking.set()
                for rate, pcm in neural.synthesize(clean_text, self.voice_id, self.rate, self.volume):
                    if self._interrupted.is_set():
                        return False
                    with sd.RawOutputStream(samplerate=rate, channels=1, dtype='int16') as stream:
                        for offset in range(0, len(pcm), 2048):
                            if self._interrupted.is_set():
                                stream.abort()
                                return False
                            block = pcm[offset:offset+2048]
                            stream.write(block)
                            samples = np.frombuffer(block, dtype='<i2').astype(np.float32)
                            rms = float(np.sqrt(np.mean(samples * samples))) / 32768
                            self.level = (time.monotonic(), rms)
                            played = True
                if played:
                    return True
            except Exception:
                if played:
                    return False
            finally:
                self._speaking.clear()
        if pyttsx3 is None:
            return False
        token = None
        try:
            self._speaking.set()
            eng = pyttsx3.init()
            # Native Windows synthesis exposes word timing instead of PCM.
            def word_started(name, location, length):
                self.level = (time.monotonic(), min(.18, .045 + length * .015))
            token = eng.connect('started-word', word_started)
            with self._engine_lock:
                self._active_engine = eng
            eng.setProperty('rate', self.rate)
            eng.setProperty('volume', self.volume)
            if self.voice_id and self.voice_id not in neural.ENGLISH:
                try:
                    eng.setProperty('voice', self.voice_id)
                except Exception:
                    pass
            if self._interrupted.is_set():
                return False
            eng.say(clean_text)
            eng.runAndWait()
            return not self._interrupted.is_set()
        except Exception:
            return False
        finally:
            if token is not None:
                eng.disconnect(token)
            with self._engine_lock:
                self._active_engine = None
            self._speaking.clear()

    def _run_worker(self) -> None:
        while not self._stop_worker.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break
            self._speak_now(item)
