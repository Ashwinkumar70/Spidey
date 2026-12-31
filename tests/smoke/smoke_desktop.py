"""Opt-in Windows test. Creates a temporary native window and sends real input only there."""

import io
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock
from urllib.request import Request, urlopen

import win32api
import win32con as wc
import win32gui as gui

os.environ["HF_HUB_OFFLINE"] = "1"
TITLE = "The Test Window"
ready = threading.Event()
clicks = []
handles = {}


def window():
    def proc(hwnd, msg, wparam, lparam):
        if msg == wc.WM_COMMAND and lparam == handles.get("button") and wparam >> 16 == 0:
            clicks.append(time.monotonic())
            return 0
        if msg == wc.WM_DESTROY:
            gui.PostQuitMessage(0)
            return 0
        return gui.DefWindowProc(hwnd, msg, wparam, lparam)

    cls = gui.WNDCLASS()
    cls.lpszClassName = "SpideySmokeWindow"
    cls.lpfnWndProc = proc
    cls.hInstance = win32api.GetModuleHandle(None)
    cls.hbrBackground = wc.COLOR_WINDOW + 1
    atom = gui.RegisterClass(cls)
    hwnd = gui.CreateWindow(
        atom, TITLE, wc.WS_OVERLAPPEDWINDOW, 170, 140, 440, 240, 0, 0, cls.hInstance, None
    )
    handles["window"] = hwnd
    for key, kind, label, y, ident in [
        ("edit", "EDIT", "", 20, 101),
        ("button", "BUTTON", "Green", 90, 102),
    ]:
        handles[key] = gui.CreateWindow(
            kind,
            label,
            wc.WS_CHILD | wc.WS_VISIBLE | wc.WS_TABSTOP | wc.WS_BORDER,
            20,
            y,
            280,
            48,
            hwnd,
            ident,
            cls.hInstance,
            None,
        )
    gui.ShowWindow(hwnd, wc.SW_SHOW)
    gui.UpdateWindow(hwnd)
    ready.set()
    gui.PumpMessages()


def main():
    from faster_whisper.audio import decode_audio

    import assistant as app
    from voice.agent import VoiceAgentStateMachine
    from voice.neural import wav_bytes
    from windows_agent.audit_logger import AuditLogger

    cursor = gui.GetCursorPos()
    threading.Thread(target=window, daemon=True).start()
    assert ready.wait(5)
    hwnd = handles["window"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        app.WINDOWS_EXECUTOR.audit = AuditLogger(root / "log")
        app.ORCHESTRATOR.journal.path = root / "tasks.db"
        windows = app.WINDOWS_EXECUTOR.windows
        all_windows = windows.list_windows
        windows.list_windows = lambda: [w for w in all_windows() if w["hwnd"] == hwnd]
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        app.BASE = "http://127.0.0.1:" + str(server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def post(route, data):
            request = Request(
                app.BASE + route,
                data=json.dumps(data).encode(),
                headers={"Origin": app.BASE, "Content-Type": "application/json"},
            )
            with urlopen(request, timeout=15) as res:
                return res.read().decode()

        def chat(command):
            response = post("/ask_stream", {"q": command})
            print(ascii(response[:250]))
            assert response.startswith("[[SPIDEY_CONFIRM:")
            pc = json.loads(response.split(":", 1)[1][:-2])
            assert pc["action_name"] == "navigate_ui" and pc["parameters"]["window"]["hwnd"] == hwnd
            result = json.loads(
                post(
                    "/windows/action",
                    {"action": "confirm", "action_id": pc["action_id"], "parameters": pc["parameters"]},
                )
            )
            print(ascii(result["message"]))
            assert result["ok"]

        try:
            print(ascii(post("/ask_stream", {"q": "Inspect The Test Window"})))
            chat(
                'In The Test Window click at 65, 40 then type "Hi Ashwin" into focused field then press End then press 7'
            )
            actual = gui.GetWindowText(handles["edit"])
            print("Edit", ascii(actual))
            assert actual == "Hi Ashwin7"
            chat("In The Test Window move the mouse to Green then left click the Green button")
            assert len(clicks) == 1
            print("Physical click received")
            cfg = app.VoiceConfigStore(root / "cfg.json")
            cfg.update({"stt_language": "en"})
            mic = MagicMock()
            mic.is_muted.return_value = False
            agent = VoiceAgentStateMachine(
                brain=app.BRAIN,
                config_store=cfg,
                mic=mic,
                tts=MagicMock(),
                action_executor=app.WINDOWS_EXECUTOR,
                history_path=root / "voice.json",
            )

            def audio(text, rate=145):
                return decode_audio(io.BytesIO(wav_bytes(text, rate=rate)))

            def sample(phrase, expected, rates):
                for rate in rates:
                    clip = audio(phrase, rate)
                    heard = agent.stt.transcribe(clip, "en").text
                    print("Heard", ascii(heard))
                    if heard.lower().replace("-", " ").strip(" .!?,") == expected:
                        return clip
                raise RuntimeError("No matching audio sample for " + phrase)

            command = sample(
                "Press the space key in the test window.",
                "press the space key in the test window",
                (145, 140, 165, 155),
            )
            mic.capture_utterance.return_value = audio("Cancel.")
            result = agent.handle_spoken_audio(command)
            print(ascii(result.get("reply")))
            assert result.get("model") == "navigate_ui" and not result["ok"] and len(clicks) == 1
            confirmation = sample("Confirm action!", "confirm action", (145, 125, 155, 165, 180, 135))
            mic.capture_utterance.return_value = confirmation
            result = agent.handle_spoken_audio(command)
            print(ascii(result.get("reply")), "Total clicks", len(clicks))
            assert result["ok"] and len(clicks) == 2
            mouse = sample(
                "Left click Green in the test window!",
                "left click green in the test window",
                (140, 165, 145, 155, 130),
            )
            result = agent.handle_spoken_audio(mouse)
            print(ascii(result.get("reply")), "Total clicks", len(clicks))
            assert result["ok"] and len(clicks) == 3
        finally:
            gui.PostMessage(hwnd, wc.WM_CLOSE, 0, 0)
            win32api.SetCursorPos(cursor)
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
