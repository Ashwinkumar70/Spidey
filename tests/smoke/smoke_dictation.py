"""Live local dictation check with Chrome's simulated microphone and synthetic speech."""

import os
import tempfile
import threading
from pathlib import Path


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    from playwright.sync_api import sync_playwright

    import assistant as app
    from voice.neural import wav_bytes

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        clip = root / "command.wav"
        clip.write_bytes(wav_bytes("Search YouTube for Kurumugil Video Song."))
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        app.BASE = "http://127.0.0.1:" + str(server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    channel="chrome",
                    chromium_sandbox=True,
                    args=[
                        "--use-fake-device-for-media-stream",
                        "--use-fake-ui-for-media-stream",
                        "--use-file-for-fake-audio-capture=" + str(clip) + "%noloop",
                    ],
                )
                page = browser.new_page()
                page.on("pageerror", lambda error: print(ascii(str(error))))
                sent = []
                page.on("request", lambda r: sent.append(r.url) if "/ask" in r.url else None)
                page.goto(app.BASE)
                page.locator("#q").fill("Draft")
                with page.expect_response("**/voice/transcribe", timeout=48000) as response:
                    page.locator("#talk").click()
                print(response.value.status, ascii(response.value.json()))
                page.wait_for_timeout(500)
                draft = page.locator("#q").input_value()
                print(ascii(draft))
                assert draft.startswith("Draft ") and "kurumugil" in draft.lower()
                assert not sent and "listening" not in page.locator("#talk").get_attribute("class")
                page.locator("#talk").click()
                page.wait_for_timeout(500)
                page.keyboard.press("Escape")
                page.wait_for_timeout(400)
                assert page.locator("#q").input_value() == draft and not sent
                assert "listening" not in page.locator("#talk").get_attribute("class")
                browser.close()
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
