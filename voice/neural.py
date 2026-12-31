"""Offline Piper synthesis shared by the listener and dashboard."""

from functools import lru_cache
import io
import os
from pathlib import Path
import re
import threading
import wave
import numpy as np
import textwrap

ROOT = Path(os.getenv('LOCALAPPDATA', Path.home())) / 'Spidey' / 'voices'
ENGLISH = {'piper:ryan': 'en_US-ryan-medium', 'piper:lessac': 'en_US-lessac-medium'}
TAMIL = 'ta_IN-google-medium'
_lock = threading.Lock()


def installed():
    return [{'id': key, 'name': f'{key.split(":")[1].title()} · Neural English + automatic Tamil'}
            for key, model in ENGLISH.items() if (ROOT / (model + '.onnx')).is_file()]


def warm_up(voice_id=''):
    """Prepare the selected model without microphone or speaker access."""
    if voice_id and voice_id not in ENGLISH:
        return
    try:
        next(synthesize("Hello.", voice_id))
    except Exception:
        return  # The speech engine falls back to a Windows voice.


@lru_cache(maxsize=3)
def _model(name):
    from piper_tts import PiperVoice
    return PiperVoice.load(ROOT / (name + '.onnx'))


_WORDS = {
    'ashwin': 'ˈæʃwɪn', 'spidey': 'ˈspaɪdi', 'notepad': 'ˈnoʊtpæd',
    'youtube': 'ˈjuːtuːb', 'ai': 'eɪ aɪ', 'vscode': 'viː ɛs koʊd',
    'hey': 'hˈeɪ', 'gemini': 'ˈdʒɛmɪnaɪ', 'chatgpt': 'tʃæt dʒiː piː tiː',
    'search': 'sˈɜːtʃ', 'your': 'jɔːɹ', 'you': 'juː', 'ready': 'ɹˈɛdi',
    'document': 'dˈɑːkjʊmənt', 'opened': 'ˈoʊpənd', "i'm": 'aɪm',
    'browser': 'bɹˈaʊzɚ', 'folder': 'fˈoʊldɚ', 'windows': 'wˈɪndoʊz',
}
_VOWELS = dict(zip('அஆஇஈஉஊஎஏஐஒஓஔ', 'a aː i iː u uː e eː aɪ o oː aʊ'.split()))
_SIGNS = dict(zip('ாிீுூெேைொோௌ்', ['aː','i','iː','u','uː','e','eː','aɪ','o','oː','aʊ','']))
_CONS = dict(zip('கஙசஞடணதநபமயரலவழளறனஜஷஸஹ', 'k ŋ s ɲ ʈ ɳ t̪ n p m j ɾ l ʋ ɻ ɭ r n dʒ ʃ s h'.split()))


@lru_cache(maxsize=2048)
def _english(word):
    import eng_to_ipa
    if word in _WORDS:
        return _WORDS[word]
    ipa = eng_to_ipa.convert(word, mode='sql')
    if ipa.endswith('*'):
        ipa = word.replace('sh','ʃ').replace('ch','tʃ').replace('th','θ').replace('c','k')
    return ipa.replace('r','ɹ').replace('g','ɡ').replace('ʧ','tʃ').replace('ʤ','dʒ')


def _phones(text):
    from num2words import num2words
    text = re.sub(r'\b[0-9]{1,9}\b', lambda m: num2words(int(m[0])), text.lower().replace('’', "'"))
    out = []
    for token in re.findall(r"[a-z]+(?:'[a-z]+)?|[\u0b80-\u0bff]+|[,.!?;: ]", text):
        if token[0].isascii():
            out.append(_english(token) if token[0].isalpha() else token)
            continue
        for index, char in enumerate(token):
            if char in _CONS:
                out.append(_CONS[char] + _SIGNS.get(token[index+1:index+2], 'a'))
            elif char in _VOWELS:
                out.append(_VOWELS[char])
    return ''.join(out).strip()


def synthesize(text, voice_id='', rate=175, volume=1.0):
    from piper_tts import SynthesisConfig
    voice = ENGLISH[voice_id or 'piper:lessac']
    if re.search(r'[\u0b80-\u0bff]', text):
        voice = TAMIL
    config = SynthesisConfig(length_scale=max(.7, min(1.6, 195 / rate)),
                             volume=volume, speaker_id=0 if voice == TAMIL else None)
    for part in textwrap.wrap(text.replace('%', ' percent'), width=170):
        with _lock:
            model = _model(voice)
            phones = _phones(part)
            if not any(ch.isalpha() for ch in phones):
                continue
            ids = model.phonemes_to_ids(list(phones))
            samples = model.phoneme_ids_to_audio(ids, config)
            peak = max(.01, float(np.abs(samples).max()))
            pcm = (samples * (30000 * volume / peak)).astype('<i2').tobytes()
        yield model.config.sample_rate, pcm


def wav_bytes(text, **options):
    output = io.BytesIO()
    parts = iter(synthesize(text, **options))
    rate, first = next(parts)
    with wave.open(output, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframesraw(first)
        for _, pcm in parts:
            wav.writeframesraw(pcm)
    return output.getvalue()
