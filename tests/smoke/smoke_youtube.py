"""Opt-in live acceptance test. Uses installed Chrome, YouTube, local Piper and Whisper."""

import io
import json
import os
import tempfile
import threading
from pathlib import Path
from time import monotonic
from urllib.request import ProxyHandler, Request, build_opener


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    from faster_whisper.audio import decode_audio

    import assistant as app
    from agents.browser_agent import browser
    from voice.agent import VoiceAgentStateMachine
    from voice.neural import wav_bytes

    def verify():
        page = browser.page
        if page is None:
            return False
        video = page.locator("#movie_player video.html5-main-video").first
        if not video.count():
            print(ascii((page.url, page.title())))
            return False
        start = video.evaluate("v => v.currentTime")
        page.wait_for_timeout(900)
        delta = video.evaluate("v => v.currentTime") - start
        print(ascii((page.url, page.title(), round(delta, 2))))
        active = video.evaluate("v => !v.paused && !v.closest('.ad-showing')")
        video.evaluate("v => v.pause()")
        return active and delta > 0.25 and "python" in page.title().lower()

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        from windows_agent.audit_logger import AuditLogger

        app.WINDOWS_EXECUTOR.audit = AuditLogger(root / "audit.jsonl")
        app.ORCHESTRATOR.journal.path = root / "tasks.db"
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        app.BASE = "http://127.0.0.1:" + str(server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:

            def chat(q):
                request = Request(
                    app.BASE + "/ask_stream",
                    data=json.dumps({"q": q, "tools": True}).encode(),
                    headers={"Origin": app.BASE, "Content-Type": "application/json"},
                )
                with build_opener(ProxyHandler({})).open(request, timeout=65) as res:
                    reply = res.read().decode()
                    print("Chat", res.headers.get("X-Spidey-Model"), ascii(reply))
                    return reply

            def first_id(query):
                from agents.browser_agent import rank_results

                rows = browser.page.locator("ytd-video-renderer a#video-title:visible").evaluate_all(
                    "nodes => nodes.map(a => ({title:a.title || a.innerText, href:a.href}))"
                )
                return rank_results(query, rows, first=True)[0][2]

            chat("Search YouTube for Python for beginners full course")
            expected = browser.pool.submit(first_id, "Python for beginners full course").result()
            chat_ok = chat("Click the first video and play it").startswith("Playing")
            chat_ok = chat_ok and expected in browser.pool.submit(lambda: browser.page.url).result()
            chat_ok = browser.pool.submit(verify).result() and chat_ok
            config = app.VoiceConfigStore(root / "config.json")
            config.update({"stt_language": "en"})

            class SpeechSink:
                response = b""

                def speak_blocking(self, text):
                    self.response = wav_bytes(text)
                    return True

            sink = SpeechSink()
            agent = VoiceAgentStateMachine(
                brain=app.BRAIN,
                config_store=config,
                tts=sink,
                action_executor=app.WINDOWS_EXECUTOR,
                history_path=root / "voice.json",
            )
            search = agent.handle_spoken_audio(
                decode_audio(io.BytesIO(wav_bytes("Open YouTube and search for Python for beginners."))),
                speak_response=False,
            )
            print("Voice search", ascii(search.get("transcript")))
            if not search.get("ok") or search.get("model") != "youtube_task":
                raise SystemExit("Voice search failed")
            expected = browser.pool.submit(first_id, "Python for beginners").result()
            audio = decode_audio(io.BytesIO(wav_bytes("Play the first video.")))
            start = monotonic()
            result = agent.handle_spoken_audio(audio, speak_response=True)
            print("Voice", ascii(result), round(monotonic() - start, 2))
            voice_ok = (
                browser.pool.submit(verify).result()
                and result.get("ok")
                and result.get("model") == "youtube_task"
            )
            voice_ok = voice_ok and expected in browser.pool.submit(lambda: browser.page.url).result()
            print("Reply audio bytes", len(sink.response))
            voice_ok = voice_ok and sink.response.startswith(b"RIFF") and len(sink.response) > 1000
            if not (chat_ok and voice_ok):
                raise SystemExit(f"Playback check failed. Chat={chat_ok}, Voice={voice_ok}")
        finally:
            server.shutdown()
            server.server_close()
            browser.close()


if __name__ == "__main__":
    main()
