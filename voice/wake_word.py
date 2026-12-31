"""Local wake-word detection for 'Hey Spidey' with openWakeWord primary & Whisper fallback.

Architecture:
  - Primary (English): openWakeWord ONNX inference on 16 kHz int16 PCM (80ms / 1280-sample frames)
    with Silero VAD when a verified custom 'Hey Spidey' .onnx/.tflite model file is configured.
  - Fallback (English / Tamil / Tanglish, or when no custom 'Hey Spidey' ONNX model is present):
    Two-stage local detector using an always-on NumPy RMS VAD gate (zero Whisper inference
    during silence) + local faster-whisper tiny INT8 verification.
"""

from collections import deque
from difflib import SequenceMatcher
from pathlib import Path
import re
import time
from typing import Any, Callable, Deque, Optional, Tuple

import numpy as np

try:
    from openwakeword.model import Model as OpenWakeWordModel
except Exception:  # pragma: no cover
    OpenWakeWordModel = None

WAKE_VARIANTS = (
    'hey spidey',
    'here spidey',
    'hey spidy',
    'hey spider',
    'hey spidey ai',
    'a spidey',
)


def normalize_wake_text(text: str) -> str:
    return re.sub(r'[^a-z0-9\s]+', '', str(text or '').lower()).strip()


def score_wake_transcript(transcript: str, target: str = 'hey spidey') -> float:
    norm = normalize_wake_text(transcript)
    if not norm:
        return 0.0
    words = norm.split()
    if len(words) < 2:
        return 0.0
    prefix = ' '.join(words[:2])
    if prefix == target or prefix in WAKE_VARIANTS:
        return 1.0
    if words[0] not in ('hey', 'hi', 'ok', 'here'):
        return 0.0
    return max(SequenceMatcher(None, name, words[1]).ratio()
               for name in ('spidey', 'spidy', 'spider'))


def wake_command(transcript: str) -> str:
    """Only an explicit leading invocation can authorize an inline command."""
    match = re.match(r'^\s*(?:hey|hi|ok)[,\s]+spid(?:ey|y)\b[,.!?:\s-]*', transcript, re.I)
    return transcript[match.end():].strip() if match else ''


def float32_to_int16_pcm(frame: np.ndarray) -> np.ndarray:
    arr = np.asarray(frame)
    if arr.dtype == np.int16:
        return arr
    clipped = np.clip(arr.astype(np.float32), -1.0, 1.0)
    return (clipped * 32767.0).astype(np.int16)


class HeySpideyWakeDetector:
    """Two-stage local VAD + Whisper fallback detector for 'Hey Spidey'."""

    def __init__(
        self,
        sample_rate: int = 16000,
        threshold: float = 0.72,
        rms_gate: float = 0.0035,
        cooldown_s: float = 2.5,
        transcribe_fn: Optional[Callable[[np.ndarray], str]] = None,
        end_silence_frames: int = 1,
    ):
        self.sample_rate = sample_rate
        self.threshold = float(threshold)
        self.rms_gate = float(rms_gate)
        self.cooldown_s = float(cooldown_s)
        self._transcribe_fn = transcribe_fn
        self.end_silence_frames = max(1, end_silence_frames)
        self._ring: Deque[np.ndarray] = deque(maxlen=150)
        self._quiet = 0
        self._overflow = False
        self._last_trigger_ts = 0.0
        self._speech_frames = 0

    def set_threshold(self, threshold: float) -> None:
        self.threshold = max(0.4, min(0.95, float(threshold)))

    def set_transcribe_fn(self, fn: Callable[[np.ndarray], str]) -> None:
        self._transcribe_fn = fn

    def reset(self) -> None:
        self._ring.clear()
        self._quiet = 0
        self._overflow = False
        self._speech_frames = 0

    def feed_frame(self, frame: np.ndarray) -> Tuple[bool, float, str]:
        """Process one 80ms mono float32 frame; returns (detected, score, transcript)."""
        now = time.monotonic()
        if now - self._last_trigger_ts < self.cooldown_s:
            return False, 0.0, ''

        mono = np.asarray(frame, dtype=np.float32)
        rms = float(np.sqrt(np.mean(mono * mono))) if mono.size else 0.0
        if self._speech_frames == 0 and rms < self.rms_gate:
            if len(self._ring) >= 2:
                self._ring.popleft()
            self._ring.append(mono.copy())
            return False, 0.0, ''

        if len(self._ring) == self._ring.maxlen:
            self._overflow = True
        self._ring.append(mono.copy())
        if rms >= self.rms_gate:
            self._speech_frames += 1
            self._quiet = 0
            return False, 0.0, ''

        self._quiet += 1
        if self._quiet < self.end_silence_frames:
            return False, 0.0, ''
        # Never interpret an incomplete recording as a command.
        if self._overflow or self._speech_frames < 3 or self._transcribe_fn is None:
            self.reset()
            return False, 0.0, ''
        audio = np.concatenate(self._ring)
        self.reset()
        transcript = self._transcribe_fn(audio)
        score = score_wake_transcript(transcript)
        if score >= self.threshold:
            self._last_trigger_ts = time.monotonic()
            return True, score, transcript
        return False, score, transcript


class HybridWakeWordDetector:
    """Coordinates openWakeWord (English ONNX primary) with Whisper VAD fallback."""

    def __init__(
        self,
        engine: str = 'auto',
        model_path: str = '',
        sample_rate: int = 16000,
        oww_threshold: float = 0.50,
        vad_threshold: float = 0.50,
        whisper_threshold: float = 0.72,
        cooldown_s: float = 2.5,
        fallback_enabled: bool = True,
        language: str = 'auto',
        transcribe_fn: Optional[Callable[[np.ndarray], str]] = None,
        oww_model_factory: Optional[Callable[..., Any]] = None,
        silence_s: float = 0.75,
    ):
        self.engine = engine
        self.model_path = str(model_path or '').strip()
        self.sample_rate = int(sample_rate)
        self.oww_threshold = float(oww_threshold)
        self.vad_threshold = float(vad_threshold)
        self.cooldown_s = float(cooldown_s)
        self.fallback_enabled = bool(fallback_enabled)
        self.language = str(language or 'auto')
        self._oww_factory = oww_model_factory or OpenWakeWordModel
        self._oww_model: Optional[Any] = None
        self._last_trigger_ts = 0.0

        self.fallback = HeySpideyWakeDetector(
            sample_rate=self.sample_rate,
            threshold=whisper_threshold,
            cooldown_s=self.cooldown_s,
            transcribe_fn=transcribe_fn,
            end_silence_frames=max(3, round(silence_s / .08)),
        )
        self._init_oww_if_available()

    def _can_use_oww(self) -> bool:
        if self.language == 'ta':
            return False  # Never claim Tamil support from an English-only OWW model
        if self.engine == 'whisper_vad':
            return False
        if not self.model_path or not Path(self.model_path).is_file():
            return False
        return self._oww_factory is not None

    def _init_oww_if_available(self) -> None:
        self._oww_model = None
        if not self._can_use_oww():
            return
        try:
            self._oww_model = self._oww_factory(
                wakeword_models=[self.model_path],
                vad_threshold=self.vad_threshold,
                inference_framework='onnx',
            )
        except Exception:
            self._oww_model = None

    @property
    def active_engine_name(self) -> str:
        if self._oww_model is not None and self.language != 'ta' and self.engine != 'whisper_vad':
            return 'openwakeword'
        return 'whisper_vad'

    def configure(
        self,
        engine: Optional[str] = None,
        model_path: Optional[str] = None,
        oww_threshold: Optional[float] = None,
        vad_threshold: Optional[float] = None,
        whisper_threshold: Optional[float] = None,
        cooldown_s: Optional[float] = None,
        fallback_enabled: Optional[bool] = None,
        language: Optional[str] = None,
        silence_s: Optional[float] = None,
    ) -> None:
        reinit = False
        if silence_s is not None:
            self.fallback.end_silence_frames = max(3, round(silence_s / .08))
        if engine is not None and engine != self.engine:
            self.engine = engine
            reinit = True
        if model_path is not None and model_path != self.model_path:
            self.model_path = model_path.strip()
            reinit = True
        if oww_threshold is not None:
            self.oww_threshold = max(0.1, min(0.95, float(oww_threshold)))
        if vad_threshold is not None and vad_threshold != self.vad_threshold:
            self.vad_threshold = max(0.0, min(0.95, float(vad_threshold)))
            reinit = True
        if whisper_threshold is not None:
            self.fallback.set_threshold(whisper_threshold)
        if cooldown_s is not None:
            self.cooldown_s = max(0.5, min(10.0, float(cooldown_s)))
            self.fallback.cooldown_s = self.cooldown_s
        if fallback_enabled is not None:
            self.fallback_enabled = bool(fallback_enabled)
        if language is not None and language != self.language:
            self.language = language
            reinit = True
        if reinit:
            self._init_oww_if_available()

    def set_threshold(self, threshold: float) -> None:
        self.fallback.set_threshold(threshold)

    def reset(self) -> None:
        self.fallback.reset()
        if self._oww_model is not None and hasattr(self._oww_model, 'reset'):
            try:
                self._oww_model.reset()
            except Exception:
                pass

    def feed_frame(self, frame: np.ndarray) -> Tuple[bool, float, str]:
        now = time.monotonic()
        if now - self._last_trigger_ts < self.cooldown_s:
            return False, 0.0, ''

        if self.active_engine_name == 'openwakeword' and self._oww_model is not None:
            try:
                pcm16 = float32_to_int16_pcm(frame)
                preds = self._oww_model.predict(pcm16)
                best_score = max((float(v) for v in preds.values()), default=0.0)
                if best_score >= self.oww_threshold:
                    self._last_trigger_ts = now
                    self.reset()
                    return True, round(best_score, 4), 'hey spidey'
                return False, round(best_score, 4), ''
            except Exception:
                if not self.fallback_enabled:
                    return False, 0.0, ''

        if not self.fallback_enabled and self.engine == 'openwakeword':
            return False, 0.0, ''

        detected, score, transcript = self.fallback.feed_frame(frame)
        if detected:
            self._last_trigger_ts = now
        return detected, score, transcript
