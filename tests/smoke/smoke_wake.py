"""Exercise the offline wake detector and planner without activating the microphone or apps."""

import io
import os

import numpy as np


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    from faster_whisper.audio import decode_audio

    from ai.task_planner import youtube_intent
    from voice.neural import wav_bytes
    from voice.stt_engine import FasterWhisperSTT
    from voice.wake_word import HybridWakeWordDetector, wake_command

    stt = FasterWhisperSTT()
    failed = []
    for phrase, expected in [
        ("Hey Spidey, open YouTube and search for Python for beginners and play it.", "youtube"),
        ("Hey Spidey.", "wake"),
        ("Open Notepad.", "ignore"),
        ("Hey Siri, open YouTube.", "ignore"),
    ]:
        detector = HybridWakeWordDetector(transcribe_fn=stt.quick_wake_transcribe)
        samples = decode_audio(io.BytesIO(wav_bytes(phrase)))
        samples = np.pad(samples, (2560, 16000))
        observed = "ignore"
        for i in range(0, len(samples), 1280):
            detected, _, text = detector.feed_frame(samples[i : i + 1280])
            if text:
                print(ascii((phrase, text)))
            if detected:
                cmd = wake_command(text)
                observed = "wake" if not cmd else "other"
                task = youtube_intent(cmd)
                if task and task[1] and not task[2] and "python" in task[0].lower():
                    observed = "youtube"
                break
        if observed != expected:
            failed.append((phrase, expected, observed))
    if failed:
        raise SystemExit(ascii(failed))
    print("All four wake checks passed.")


if __name__ == "__main__":
    main()
