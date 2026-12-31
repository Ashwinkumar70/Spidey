"""Modular local Speech-to-Text engine using faster-whisper (CPU INT8)."""

from dataclasses import dataclass
from difflib import SequenceMatcher
import re
import threading
import time
from typing import Optional

import numpy as np


def _tamil_names(query, names):
    """Correct minor spelling variations only for an unambiguous saved Tamil name."""
    def similar(word, name):
        if SequenceMatcher(None, word, name).ratio() >= .82:
            return True
        # Ignore vowel signs for a second comparison of longer names.
        a, b = (re.sub(r'[\u0bbe-\u0bcd]', '', x) for x in (word, name))
        return (len(b) >= 5 and len(a) >= 4 and a[-2:] == b[-2:]
                and SequenceMatcher(None, a, b).ratio() >= .88)

    def nearest(match):
        word = match[0]
        if word in names:
            return word
        candidates = [name for name in names if name[:2] == word[:2] and ' ' not in name
                      and similar(word, name)]
        return candidates[0] if len(candidates) == 1 else word
    return re.sub(r'[\u0b80-\u0bff]{7,}', nearest, query)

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
        self.names = ''
        self._lock = threading.Lock()

    def _search_pass(self, model, audio, text, language):
        """Use name hints only for recognized YouTube searches, never for approval or desktop input."""
        from ai.task_planner import youtube_intent
        wake = re.match(r'^(?:hey|hi|ok)[,\s]+spid(?:ey|y)\b[,.!?:\s-]*', text, re.I)
        request = text[wake.end():] if wake else text
        if re.match(r'^you\s*tube[ ,]+open\b.*\bsearch\b', request, re.I) and not re.search(r'pannu|[\u0b80-\u0bff]', request, re.I):
            return text
        intent = youtube_intent(request)
        if intent and (intent[1] or not intent[0]):
            return text
        if not intent and not request.startswith(('யூடியூப', 'யூட்யூப', 'உடியூப')):
            return text
        names = str(self.names or '')[:300]
        tamil = language in ('ta', 'te', 'hi', 'ml', 'kn') or re.search(r'[\u0b80-\u0bff]', request)
        mixed = re.match(r'^you\s*tube\b', request, re.I) and not re.match(r'^youtube[ ,]+search for ', request, re.I)
        tamil_names = [n.strip() for n in names.split(',') if re.search(r'[\u0b80-\u0bff]', n)]
        latin_names = ', '.join(n.strip() for n in names.split(',') if n.strip() not in tamil_names)
        if tamil:
            hints = self._native_hints()
        elif mixed:
            hints = f'YouTube la, {latin_names}, Chennai, search pannu, video song, யூடியூபில், {", ".join(tamil_names)}, பாடல், தேடு, சென்னை'
        else:
            hints = f'YouTube, {latin_names}, Tamil, Chennai, Ashwin, Sita Ramam, Thirukkural, Tamil Nadu, search pannu'
        try:
            segments, _ = model.transcribe(audio, language='ta' if tamil else 'en',
                                           beam_size=4, vad_filter=True, hotwords=hints, temperature=0)
            candidate = ' '.join(s.text.strip() for s in segments).strip()
        except Exception:
            return text
        new = youtube_intent(candidate)
        if not new or not new[0] or new[1] or (intent and intent[2] and not new[2]):
            return text
        query = _tamil_names(new[0], tamil_names)
        if re.search(r'(\b\w+\b)(?:[,\s]+\1\b){2,}|தேடு[, ]', query, re.I):
            return text
        # Keep the first reading unless the second pass resolves a vocabulary term.
        terms = [n.strip() for n in names.split(',') if n.strip()]
        terms.extend(['Chennai', 'Thirukkural', 'Tamil Nadu', 'Sita Ramam'])
        def matches(query):
            return {n for n in terms if re.search(r'(?<!\w)' + re.escape(n) + r'(?!\w)', query, re.I)}
        old = matches(intent[0]) if intent else set()
        found = matches(query)
        structured = re.search(r'(?:search\s+pannu(?:nga)?|தேடு(?:ங்க|ங்கள்)?|தேடவும்|பண்ணு(?:ங்க)?)[,.!?]*$', candidate, re.I)
        if (found > old and (not mixed or structured)) or (structured and found >= old):
            return ('Hey Spidey, ' if wake else '') + 'Search YouTube for ' + query
        return text

    def set_model_size(self, model_size: str) -> None:
        if model_size in ('tiny', 'base', 'small') and model_size != self.model_size:
            with self._lock:
                self.model_size = model_size
                self._model = None

    def _native_hints(self):
        terms = [n.strip() for n in str(self.names or '')[:300].split(',') if re.search(r'[\u0b80-\u0bff]', n)]
        return ', '.join(['யூடியூபில்', *terms, 'சென்னை', 'பாடல்', 'தேடு', 'தேடுங்கள்'])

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

    def warm_up(self):
        try:
            self._ensure_model()
        except Exception:
            # The first transcription can retry if the model is still being installed.
            pass

    def quick_wake_transcribe(self, audio: np.ndarray) -> str:
        """Short low-latency transcription for 'Hey Spidey' wake verification."""
        if audio is None or audio.size < 1600:
            return ''
        try:
            model = self._ensure_model()
            segments, _ = model.transcribe(
                audio,
                language='en',
                beam_size=3,
                vad_filter=False,
                hotwords='Hey Spidey, Notepad, Microsoft Word, Excel, PowerPoint, Chrome, YouTube, Apple Music, playlist, Melody Songs, Ashwin',
            )
            text = ' '.join(seg.text.strip() for seg in segments).strip()
            # Recheck only a short, ambiguous name. Never infer a task from a retry.
            if audio.size <= 3 * 16000 and re.fullmatch(r"he(?:['’]s| is) spid(?:ey|y)[.!?]*", text, re.I):
                retry, _ = model.transcribe(audio, language='en', beam_size=1,
                                            vad_filter=False, hotwords='Hey Spidey!')
                candidate = ' '.join(seg.text.strip() for seg in retry).strip()
                if re.fullmatch(r'hey[,\s]+spid(?:ey|y)[.!?]*', candidate, re.I):
                    return candidate
            if re.match(r'^(?:hey|hi|ok)[,\s]+spid(?:ey|y)\b', text, re.I):
                return self._search_pass(model, audio, text, 'en')
            return text
        except Exception:
            return ''

    def transcribe(self, audio: np.ndarray, language: Optional[str] = None) -> TranscriptionResult:
        if audio is None or audio.size == 0:
            return TranscriptionResult(ok=False, text='', error='Empty audio.')
        t0 = time.perf_counter()
        try:
            model = self._ensure_model()
            lang_arg = None if (not language or language == 'auto') else language
            native = lang_arg == 'ta'
            segments, info = model.transcribe(
                audio,
                language=lang_arg,
                beam_size=4 if native else 2,
                vad_filter=True,
                hotwords=self._native_hints() if native else 'Spidey, Notepad, Microsoft Word, Excel, PowerPoint, Chrome, YouTube, Apple Music, playlist, Melody Songs, Melody Song, Ashwin',
            )
            text = ' '.join(seg.text.strip() for seg in segments).strip()
            detected_lang = getattr(info, 'language', None) or lang_arg or 'en'
            if re.search(r'\bapple music\b', text, re.I) and re.search(r'\b(?:play ?list|plotlist)\b', text, re.I):
                # Restrict a vocabulary retry to already-recognized library requests.
                from ai.spoken_requests import apple_intent, repair
                first = apple_intent(repair(text))
                terms = ['Melody Songs', 'Melody Song'] + [n.strip() for n in self.names.split(',') if n.strip()]
                known = {n.casefold() for n in terms}
                if first and first[0] == 'playlist' and first[1] and first[1].casefold() not in known:
                    try:
                        retry, _ = model.transcribe(audio, language='en', beam_size=4, temperature=0,
                            hotwords='Apple Music, playlist, ' + ', '.join(terms) + ', open, play')
                        candidate = ' '.join(seg.text.strip() for seg in retry)
                        second = apple_intent(repair(candidate))
                        if (second and second[0] == 'playlist' and second[1].casefold() in known
                                and SequenceMatcher(None, first[1].casefold(), second[1].casefold()).ratio() >= .8):
                            text = candidate
                    except Exception:
                        pass
            if re.search(r'you\s*tube|யூடியூப|யூட்யூப|உடியூப', text, re.I):
                refined = self._search_pass(model, audio, text, lang_arg or detected_lang)
                if (not lang_arg and refined == text and detected_lang == 'en'
                        and re.match(r'^youtube[,\s]+(?!search\b|play\b)', text, re.I)):
                    refined = self._search_pass(model, audio, text, 'ta')
                text = refined
                if re.search(r'[\u0b80-\u0bff]', text):
                    detected_lang = 'ta'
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
