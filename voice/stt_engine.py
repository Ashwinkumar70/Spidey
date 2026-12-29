"""Modular local Speech-to-Text engine using faster-whisper (CPU INT8)."""

from dataclasses import dataclass
import threading
import time
from typing import Optional

import numpy as np

try:
    from faster_whisper import WhisperModel
except Exception:  # pragma: no cover
    WhisperModel = None


@dataclass
class TranscriptionResult:
    ok: bool
    text: str = ''
    language: str = 'en'
    duration_s: float = 0.0
    error: str = ''


class STTEngine:
    def transcribe(self, audio: np.ndarray, language: Optional[str] = None) -> TranscriptionResult:
        raise NotImplementedError


class FasterWhisperSTT(STTEngine):
    """CPU-friendly local Whisper STT (INT8, lazy-loaded, no CUDA required)."""

    def __init__(self, model_size: str = 'tiny', compute_type: str = 'int8', cpu_threads: int = 4):
        self.model_size = model_size if model_size in ('tiny', 'base', 'small') else 'tiny'
        self.compute_type = compute_type
        self.cpu_threads = cpu_threads
        self._model = None
        self._lock = threading.Lock()

    def set_model_size(self, model_size: str) -> None:
        if model_size in ('tiny', 'base', 'small') and model_size != self.model_size:
            with self._lock:
                self.model_size = model_size
                self._model = None

    def _ensure_model(self):
        if WhisperModel is None:
            raise RuntimeError('faster-whisper is not installed.')
        with self._lock:
            if self._model is None:
                self._model = WhisperModel(
                    self.model_size,
                    device='cpu',
                    compute_type=self.compute_type,
                    cpu_threads=self.cpu_threads,
                )
            return self._model

    def quick_wake_transcribe(self, audio: np.ndarray) -> str:
        """Short low-latency transcription for 'Hey Spidey' wake verification."""
        if audio is None or audio.size < 1600:
            return ''
        try:
            model = self._ensure_model()
            segments, _ = model.transcribe(
                audio,
                language='en',
                beam_size=1,
                best_of=1,
                vad_filter=False,
                initial_prompt='Hey Spidey.',
            )
            return ' '.join(seg.text.strip() for seg in segments).strip()
        except Exception:
            return ''

    def transcribe(self, audio: np.ndarray, language: Optional[str] = None) -> TranscriptionResult:
        if audio is None or audio.size == 0:
            return TranscriptionResult(ok=False, text='', error='Empty audio.')
        t0 = time.perf_counter()
        try:
            model = self._ensure_model()
            lang_arg = None if (not language or language == 'auto') else language
            segments, info = model.transcribe(
                audio,
                language=lang_arg,
                beam_size=2,
                vad_filter=True,
                hotwords='Spidey, Notepad, Microsoft Word, Excel, PowerPoint, Chrome, YouTube, Ashwin',
            )
            text = ' '.join(seg.text.strip() for seg in segments).strip()
            detected_lang = getattr(info, 'language', None) or lang_arg or 'en'
            return TranscriptionResult(
                ok=bool(text),
                text=text,
                language=detected_lang,
                duration_s=round(time.perf_counter() - t0, 3),
                error='' if text else 'No speech recognized.',
            )
        except Exception as exc:
            return TranscriptionResult(
                ok=False,
                text='',
                duration_s=round(time.perf_counter() - t0, 3),
                error=str(exc),
            )
