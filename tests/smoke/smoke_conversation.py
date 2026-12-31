"""End-to-end dashboard test. Synthetic microphone, local STT/TTS, controlled reply stream."""

import base64
import os
import threading
from unittest.mock import patch


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    from playwright.sync_api import sync_playwright

    import assistant as app
    from voice.neural import wav_bytes

    clips = [
        base64.b64encode(wav_bytes(t)).decode()
        for t in ("Tell me about the ocean.", "What about the mountains?")
    ]
    from voice.stt_engine import TranscriptionResult

    clock_input = TranscriptionResult(True, "What time is it?", "en")
    original_stream = app.BRAIN.stream_reply
    turns = []
    release = threading.Event()

    def reply(**kw):
        turns.append(kw)
        if len(turns) == 1:
            yield "The ocean covers most of the planet and contains many kinds of living things. This queued sentence should never play. "
            release.wait(30)
            yield "This sentence must be cancelled."
        else:
            yield "Mountains are beautiful."

    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    app.BASE = "http://127.0.0.1:" + str(server.server_port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with patch.object(app.BRAIN, "stream_reply", side_effect=reply), sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", chromium_sandbox=True)
            page = browser.new_page()
            page.set_default_timeout(35000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            # Feed recorded PCM through the browser's actual microphone graph.
            page.add_init_script("""window.testMic = {starts:[], stops:[], count:0};
                navigator.mediaDevices.getUserMedia = async () => {
                  const m = window.testMic;
                  m.count++;
                  m.ctx = new AudioContext();
                  await m.ctx.resume();
                  m.dest = m.ctx.createMediaStreamDestination();
                  m.track = m.dest.stream.getAudioTracks()[0];
                  return m.dest.stream;
                };
                window.say = async data => {
                  const m = window.testMic;
                  const node = m.ctx.createBufferSource();
                  node.buffer = await m.ctx.decodeAudioData(Uint8Array.from(atob(data), c => c.charCodeAt(0)).buffer);
                  node.connect(m.dest);
                  node.start();
                };
                const start = AudioBufferSourceNode.prototype.start;
                const stop = AudioBufferSourceNode.prototype.stop;
                AudioBufferSourceNode.prototype.start = function(...args) {
                  if (this.context !== testMic.ctx) testMic.starts.push(performance.now());
                  return start.apply(this,args);
                };
                AudioBufferSourceNode.prototype.stop = function(...args) {
                  if (this.context !== testMic.ctx) testMic.stops.push(performance.now());
                  return stop.apply(this,args);
                };""")
            page.goto(app.BASE)
            page.locator("#live-start").click()
            page.wait_for_function(
                "testMic.track && document.querySelector('#live-status').textContent.includes('Listening')"
            )
            page.evaluate("say", clips[0])
            page.wait_for_function("testMic.starts.length === 1")
            assert not release.is_set() and turns[0]["spoken"] and turns[0]["mode"] == "fast"
            print("First audio started before final reply", ascii(turns[0]["q"]))
            page.evaluate("data => {testMic.overlap=performance.now();return say(data)}", clips[1])
            page.wait_for_function("testMic.stops.length === 1")
            delay = page.evaluate("testMic.stops[0]-testMic.overlap")
            print("Interrupted after", round(delay), "ms")
            assert delay < 1500
            release.set()
            page.wait_for_function("testMic.starts.length === 2")
            page.wait_for_function(
                "document.querySelector('#live-status').textContent.includes('auto-send')"
            )
            print("Follow-up", ascii(turns[1]["q"]))
            assert turns[1]["history"][0]["text"] == turns[0]["q"]
            assert page.evaluate("testMic.count") == 1
            assert page.evaluate("testMic.starts.length") == 2
            assert "ocean" in turns[0]["q"].lower() and "mountain" in turns[1]["q"].lower()
            # A real local clock response exercises the unmocked Spidey brain.
            with patch.object(app.BRAIN, "stream_reply", wraps=original_stream):
                with patch.object(app.DICTATION, "transcribe", return_value=clock_input):
                    page.evaluate("say", clips[0])
                    page.wait_for_function("testMic.starts.length === 3")
                    assert "Local time is" in page.locator(".msg-bubble").last.inner_text()
                    page.locator("#live-interrupt").click()
                    assert page.evaluate(
                        'testMic.stops.length === 2 && testMic.track.readyState === "live"'
                    )
                    print("Built-in clock and manual interruption passed")
            page.locator("#live-end").click()
            assert page.evaluate("testMic.track.readyState === 'ended'")
            page.locator("#live-start").click()
            page.wait_for_function('testMic.count === 2 && testMic.track.readyState === "live"')
            page.keyboard.press("Escape")
            assert page.evaluate("testMic.track.readyState === 'ended'")
            assert not errors and len(turns) == 2, errors
            print("Three turns, single microphone session, End and Escape released tracks")
            browser.close()
    finally:
        release.set()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
