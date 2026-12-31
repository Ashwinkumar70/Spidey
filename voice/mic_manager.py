"""Dedicated Windows microphone manager using sounddevice with single-stream locking."""

import threading
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np

try:
    import sounddevice as sd
except Exception:  # pragma: no cover
    sd = None

SAMPLE_RATE = 16000


class MicrophoneError(RuntimeError):
    """Raised when the microphone is missing or fails."""


class MicrophoneManager:
    def __init__(self, sample_rate: int = SAMPLE_RATE, device: Optional[int] = None):
        self.sample_rate = sample_rate
        self.device = device
        self._stream_lock = threading.Lock()
        self._muted = False
        self.level = (0.0, 0.0)

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if muted:
            self.level = (0.0, 0.0)

    def is_muted(self) -> bool:
        return self._muted

    def set_device(self, device: Optional[int]) -> None:
        self.device = device

    def list_input_devices(self) -> List[Dict[str, Any]]:
        if sd is None:
            return []
        try:
            devices = sd.query_devices()
            default_in = sd.default.device[0] if isinstance(sd.default.device, (list, tuple)) else None
            out: List[Dict[str, Any]] = []
            for idx, dev in enumerate(devices):
                if int(dev.get('max_input_channels', 0)) > 0:
                    out.append({
                        'index': idx,
                        'name': str(dev.get('name', f'Microphone {idx}')),
                        'samplerate': float(dev.get('default_samplerate', self.sample_rate)),
                        'is_default': idx == default_in,
                    })
            return out
        except Exception:
            return []

    def has_microphone(self) -> bool:
        return len(self.list_input_devices()) > 0

    def capture_utterance(
        self,
        timeout_s: float = 10.0,
        silence_s: float = 1.3,
        rms_threshold: float = 0.003,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> np.ndarray:
        """Capture spoken command audio after wake detection, stopping on silence or timeout."""
        if self._muted:
            return np.zeros(0, dtype=np.float32)
        if sd is None:
            raise MicrophoneError('Audio input library (sounddevice) is unavailable.')
        if not self.has_microphone():
            raise MicrophoneError('No active Windows microphone detected.')

        with self._stream_lock:
            block_samples = int(self.sample_rate * 0.08)  # 80ms frames
            frames: List[np.ndarray] = []
            speech_started = False
            last_voice_ts = time.monotonic()
            start_ts = last_voice_ts

            try:
                with sd.InputStream(
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype='float32',
                    device=self.device,
                    blocksize=block_samples,
                ) as stream:
                    while True:
                        if is_cancelled and is_cancelled():
                            break
                        if self._muted:
                            break
                        now = time.monotonic()
                        if now - start_ts >= timeout_s:
                            break
                        chunk, _overflowed = stream.read(block_samples)
                        mono = np.asarray(chunk[:, 0], dtype=np.float32)
                        frames.append(mono.copy())
                        rms = float(np.sqrt(np.mean(mono * mono))) if mono.size else 0.0
                        self.level = (time.monotonic(), rms)
                        if rms >= rms_threshold:
                            speech_started = True
                            last_voice_ts = now
                        elif speech_started and (now - last_voice_ts >= silence_s):
                            break
                        elif not speech_started and (now - start_ts >= min(5.0, timeout_s)):
                            break
            except Exception as exc:
                raise MicrophoneError(f'Microphone capture failed: {exc}') from exc

            if not speech_started or not frames:
                return np.zeros(0, dtype=np.float32)
            return np.concatenate(frames, axis=0)

    def test_microphone(self, duration_s: float = 1.2) -> Dict[str, Any]:
        """Record a brief test sample and return RMS level and device health."""
        if sd is None:
            return {'ok': False, 'error': 'sounddevice is not installed.'}
        devices = self.list_input_devices()
        if not devices:
            return {'ok': False, 'error': 'No microphone found.'}
        with self._stream_lock:
            try:
                n_samples = int(self.sample_rate * duration_s)
                rec = sd.rec(
                    n_samples,
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype='float32',
                    device=self.device,
                )
                sd.wait()
                rms = float(np.sqrt(np.mean(rec * rec))) if rec.size else 0.0
                return {
                    'ok': True,
                    'rms': round(rms, 5),
                    'devices_count': len(devices),
                    'active_device': self.device,
                }
            except Exception as exc:
                return {'ok': False, 'error': str(exc)}
