"""Exercise informal speech without launching apps, sending text or playing media."""

import time
from io import BytesIO

from faster_whisper.audio import decode_audio

from ai.spoken_requests import apple_intent, repair
from ai.task_planner import youtube_intent
from voice.neural import wav_bytes
from voice.stt_engine import FasterWhisperSTT


def main():
    stt = FasterWhisperSTT("base")
    from voice.config import VoiceConfigStore

    stt.names = VoiceConfigStore().get()["stt_names"]
    stt.warm_up()
    failures = 0
    for phrase, expected in [
        ("Open the YouTube and play a song.", ("", True, True)),
        (
            "Uh, can you, can you open Apple Music and play my melody songs playlist?",
            ("playlist", "melody songs"),
        ),
        (
            "Open Apple Music and play, I have a playlist of melody song, play the playlist.",
            ("playlist", "melody song"),
        ),
        ("Play my Melody Songs playlist on Apple Music.", ("playlist", "melody songs")),
        ("YouTube open and search Python tutorial.", "python"),
        ("Hey Spidey.", "wake"),
    ]:
        audio = decode_audio(BytesIO(wav_bytes(phrase)))
        started = time.monotonic()
        if expected == "wake":
            from voice.wake_word import score_wake_transcript

            text = stt.quick_wake_transcribe(audio)
            passed = score_wake_transcript(text) >= 0.72
        else:
            text = stt.transcribe(audio).text
            q = repair(text).lower()
            intent = apple_intent(q) or youtube_intent(q)
            passed = (intent and "python" in intent[0]) if expected == "python" else intent == expected
        print("OK" if passed else "MISS", round(time.monotonic() - started, 2), ascii(text))
        failures += int(not passed)
    if failures:
        raise SystemExit(f"{failures} missed commands")


if __name__ == "__main__":
    main()
