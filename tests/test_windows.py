import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

from ai.brain import SpideyBrain
from tests.support import isolated_dashboard


def setUpModule():
    global app
    app = isolated_dashboard()


class WindowsTests(unittest.TestCase):
    def test_desktop_navigation_commands(self):
        from windows_agent import desktop
        from windows_agent.action_planner import ActionPlanner

        planner = ActionPlanner()
        for source in ("chat", "voice"):
            for text, name in [
                ("List installed apps matching Office", "list_apps"),
                ("Inspect Calculator", "inspect_ui"),
                ("Read window Calculator", "read_ui"),
                ("Press Ctrl+F in Notepad", "navigate_ui"),
                ("Move mouse to Seven in Calculator", "navigate_ui"),
                ("In Clock scroll down", "navigate_ui"),
                ("Open Clock", "installed_launch"),
                ("Run Task Manager as administrator", "admin_launch"),
            ]:
                req, err = planner.plan(text, source)
                self.assertFalse(err)
                self.assertEqual(req.action_name, name, text)
                self.assertEqual(req.requested_by, source)
                if name not in ("list_apps", "inspect_ui"):
                    self.assertEqual(req.risk_level, "high")
        req, _ = planner.plan('In Editor type "hello then click Send" into Search then press Tab')
        self.assertEqual(
            req.parameters["steps"],
            [
                {"op": "type", "arg": "Search", "text": "hello then click Send"},
                {"op": "press", "arg": "Tab"},
            ],
        )
        for text in ("In Editor press Win+R", 'In Editor type "bad"', "In Editor scroll sideways"):
            req, error = planner.plan(text)
            self.assertIsNone(req)
            self.assertTrue(error)
        windows = MagicMock()
        windows.list_windows.return_value = [{"title": "One - Editor"}, {"title": "Two - Editor"}]
        with self.assertRaises(desktop.DesktopError):
            desktop._window(windows, "Editor")

    def test_window_positions_and_spoken_controls(self):
        from windows_agent import desktop

        for source in ("voice", "chat"):
            req, err = app.ActionPlanner().plan(
                "In Editor click at 65, 40 then type Hi Ashwin into focused field then press the space key",
                source,
            )
            self.assertFalse(err)
            self.assertEqual(req.risk_level, "high")
            steps = req.parameters["steps"]
            self.assertEqual(steps[0]["point"], [65, 40])
            self.assertEqual(steps[1]["text"], "Hi Ashwin")
            self.assertEqual(desktop._key_codes(steps[2]["arg"]), [32])
            req, err = app.ActionPlanner().plan("Left-click on the Green button in Editor", source)
            self.assertEqual(req.parameters["steps"], [{"op": "left click", "arg": "Green button"}])
        for point in ((-1, 0), (120, 0), (0, 90)):
            with self.assertRaises(desktop.DesktopError):
                desktop._check_point(point, (0, 0, 120, 90))

    def test_pointer_rejects_occlusion_and_resize(self):
        from windows_agent import desktop

        with (
            patch("win32gui.GetForegroundWindow", return_value=42),
            patch("win32gui.GetClientRect", return_value=(0, 0, 50, 60)),
            patch("win32gui.WindowFromPoint", return_value=13),
            patch("win32gui.GetAncestor", return_value=13),
            patch("win32api.SetCursorPos") as move,
            patch("win32api.mouse_event") as click,
        ):
            with self.assertRaisesRegex(desktop.DesktopError, "covered"):
                desktop._pointer(42, (10, 10), "click")
            with self.assertRaisesRegex(desktop.DesktopError, "resized"):
                desktop._act(
                    None, None, 42, dict(op="click", arg="at 10, 10", point=[10, 10]), [0, 0, 60, 60]
                )
            move.assert_not_called()
            click.assert_not_called()

    def test_desktop_navigation_confirmation(self):
        from windows_agent.action_planner import ActionPlanner
        from windows_agent.executor import ActionExecutor

        windows = MagicMock()
        windows.list_windows.return_value = [{"title": "Calculator", "hwnd": 10, "pid": 20}]
        executor = ActionExecutor(windows=windows, audit=MagicMock())
        planner = ActionPlanner()
        req, _ = planner.plan("In Calculator click Seven then click Plus")
        with patch("windows_agent.desktop.run", return_value=(True, "Done", {})) as run:
            pending = executor.execute_request(req)
            self.assertEqual(pending.status, "awaiting_confirmation")
            run.assert_not_called()
            req.parameters["steps"][0]["arg"] = "Nine"
            self.assertFalse(executor.confirm_and_execute(req.action_id, req.parameters).ok)
            run.assert_not_called()
            req.parameters["steps"][0]["arg"] = "Seven"
            self.assertTrue(executor.confirm_and_execute(req.action_id, req.parameters).ok)
            self.assertFalse(executor.confirm_and_execute(req.action_id, req.parameters).ok)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0].parameters["steps"][0]["arg"], "Seven")
            req, _ = planner.plan("In Calculator click Clear")
            executor.execute_request(req)
            executor.permissions.set_emergency_stop(True)
            self.assertFalse(executor.confirm_and_execute(req.action_id, req.parameters).ok)
            run.assert_called_once()

    def test_desktop_app_identity(self):
        from contextlib import nullcontext

        from windows_agent.action_planner import ActionPlanner
        from windows_agent.executor import ActionExecutor

        planner = ActionPlanner()
        executor = ActionExecutor(audit=MagicMock())
        app = MagicMock(Path="clock!1", Name="Clock")
        with (
            patch("windows_agent.desktop.apartment", nullcontext),
            patch("windows_agent.desktop.resolve_app", return_value=app),
        ):
            req, _ = planner.plan("Open Clock")
            pending = executor.execute_request(req)
            self.assertEqual(pending.status, "awaiting_confirmation")
            app.Path = "clock!2"
            self.assertFalse(executor.confirm_and_execute(req.action_id, req.parameters).ok)
            app.InvokeVerb.assert_not_called()
            with (
                patch("windows_agent.desktop._executable", return_value="example.exe"),
                patch("win32api.ShellExecute") as shell,
            ):
                req, _ = planner.plan("Run Clock as administrator")
                pending = executor.execute_request(req)
                self.assertIn("administrator", pending.message)
                shell.assert_not_called()
                self.assertTrue(executor.confirm_and_execute(req.action_id, req.parameters).ok)
                shell.assert_called_once_with(0, "runas", "example.exe", None, None, 1)

    def test_shared_desktop_tasks(self):
        from windows_agent.action_planner import ActionPlanner
        from windows_agent.executor import ActionExecutor

        planner = ActionPlanner()
        executor = ActionExecutor(apps=MagicMock(), audit=MagicMock())
        executor.apps.launch.return_value = (True, "Opened.", {})
        for source in ("chat", "voice"):
            for command, expected in [
                ("Open Paint and Calculator", "open_apps"),
                ("Can you open Chrome and search for C++ tips", "browser_search"),
                ("open YouTube and search for tutorials", "browser_search"),
                ('Open Word and type "set volume to 20"', "office_write"),
                ("open Microsoft Excel and enter hello", "office_write"),
                ('Open PowerPoint and write "Demo"', "office_write"),
                ("show files in Documents", "list_directory"),
                ("open downloads", "open_folder"),
                ("open file report.pdf", "open_file"),
                ("copy file report.pdf to downloads", "copy_file"),
                ("rename report.pdf to final.pdf", "rename_file"),
                ("move file report.pdf to Desktop", "move_file"),
                ("restore Chrome", "restore_window"),
            ]:
                req, err = planner.plan(command, source)
                self.assertEqual(err, "")
                self.assertEqual(req.action_name, expected, command)
                self.assertEqual(req.requested_by, source)
        req, _ = planner.plan("Open Chrome and search for C++ tips")
        self.assertTrue(executor.execute_request(req).ok)
        executor.apps.launch.assert_called_with(
            "chrome", args=["https://www.google.com/search?q=C%2B%2B+tips"]
        )
        req, _ = planner.plan("Open Calculator then open Paint")
        self.assertTrue(executor.execute_request(req).ok)
        self.assertEqual(executor.apps.launch.call_count, 3)
        self.assertIsNone(planner.plan("Open Calculator then delete file example.txt")[0])
        executor.permissions.set_emergency_stop(True)
        self.assertFalse(executor.execute_request(planner.plan("Open Paint and Calculator")[0]).ok)
        self.assertEqual(executor.apps.launch.call_count, 3)

    def test_notepad_write(self):
        from windows_agent.action_planner import ActionPlanner
        from windows_agent.application_manager import ApplicationManager
        from windows_agent.executor import ActionExecutor
        from windows_agent.notepad import open_and_write

        planner = ActionPlanner()
        executor = ActionExecutor(audit=MagicMock())
        for command, expected in [
            ('open Notepad and type the text "Hi Ashwin"', "Hi Ashwin"),
            ("Open Notepad and write “வணக்கம் 👋”.", "வணக்கம் 👋"),
            ('start notepad then type "set volume to 90%"', "set volume to 90%"),
            ("launch notepad, type hello there", "hello there"),
            ("open notepad and type '  A+B ^C  '", "  A+B ^C  "),
        ]:
            req, error = planner.plan(command)
            self.assertEqual(error, "")
            self.assertEqual(req.action_name, "notepad_write")
            with patch("windows_agent.notepad.open_and_write", return_value=(True, "Done", {})) as write:
                self.assertTrue(executor.execute_request(req).ok)
                write.assert_called_once_with(executor.apps, expected)
        self.assertEqual(planner.plan("open Notepad")[0].action_name, "open_application")
        self.assertIsNone(planner.plan('open Notepad and type "unfinished')[0])
        self.assertIsNone(planner.plan('open Notepad and type ""')[0])
        with patch("windows_agent.notepad._editors", return_value={}):
            self.assertFalse(open_and_write(ApplicationManager(allowed_apps=[]), "test")[0])

    def test_notepad_new_editor_only(self):
        from windows_agent.notepad import open_and_write

        apps = MagicMock()
        apps.launch.return_value = True, "Opened", {}
        with (
            patch(
                "windows_agent.notepad._editors",
                side_effect=[{1: 10}, {1: 10}, {1: 10, 2: 11}, {1: 10, 2: 11}],
            ),
            patch("win32gui.IsWindowVisible", return_value=True),
            patch("win32gui.GetForegroundWindow", return_value=10),
            patch("win32gui.IsWindowEnabled", return_value=True),
            patch("windows_agent.notepad._write", return_value=True) as insert,
        ):
            self.assertTrue(open_and_write(apps, "test")[0])
            apps.launch.assert_called_once_with("notepad")
            insert.assert_called_once_with(2, "test")

    def test_shared_windows_controls(self):
        from windows_agent.action_planner import ActionPlanner
        from windows_agent.executor import ActionExecutor

        with tempfile.TemporaryDirectory(dir=Path.home()) as directory:
            root = Path(directory)
            path = root / "controls.json"
            web = ActionExecutor(settings_path=path, audit=MagicMock())
            voice = ActionExecutor(settings_path=path, audit=MagicMock())
            web.update_settings({"allowed_roots": [str(root)], "emergency_stop": True})
            req, _ = ActionPlanner().plan("Create a folder called Example", requested_by="voice")
            self.assertEqual(voice.execute_request(req).status, "blocked")
            web.update_settings({"emergency_stop": False})
            self.assertEqual(voice.execute_request(req).status, "awaiting_confirmation")
            self.assertEqual(voice.files.allowed_roots, [root.resolve()])
            web.update_settings({"enabled": False})
            self.assertFalse(voice.confirm_and_execute(req.action_id, req.parameters).ok)
            self.assertFalse((root / "Example").exists())
            with self.assertRaises(ValueError):
                web.update_settings({"allowed_roots": [str(root / "missing")]})
            path.write_text("invalid", encoding="utf8")
            voice.refresh_settings()
            self.assertTrue(voice.permissions.emergency_stopped)

    def test_screen_confirmation(self):
        from windows_agent.action_planner import ActionPlanner
        from windows_agent.executor import ActionExecutor

        screen = MagicMock()
        executor = ActionExecutor(screen=screen, audit=MagicMock())
        executor.permissions.confirm_medium = False
        req, _ = ActionPlanner().plan("Take a screenshot", requested_by="chat")
        response = executor.execute_request(req)
        self.assertEqual(response.status, "awaiting_confirmation")
        self.assertIn("Gemini", response.message)
        screen.capture_and_analyze.assert_not_called()
        executor.cancel_action(req.action_id)
        self.assertFalse(executor.confirm_and_execute(req.action_id, req.parameters).ok)
        screen.capture_and_analyze.assert_not_called()

    def test_search_skips_protected_folders(self):
        from windows_agent.file_manager import FileManager

        with tempfile.TemporaryDirectory(dir=Path.home()) as directory:
            root = Path(directory)
            protected = root / "AppData"
            protected.mkdir()
            (protected / "hidden.txt").touch()
            (root / "visible.txt").touch()
            ok, _, data = FileManager([root]).search_files("txt")
            self.assertTrue(ok)
            self.assertEqual(data["files"], [str(root.resolve() / "visible.txt")])

    def test_windows_agent_stage2(self):
        import http.client
        import time as _time

        from voice.agent import VoiceAgentStateMachine
        from voice.config import VoiceConfigStore
        from voice.stt_engine import TranscriptionResult
        from windows_agent.action_planner import ActionPlanner
        from windows_agent.action_registry import ActionRegistry
        from windows_agent.application_manager import ApplicationManager
        from windows_agent.audit_logger import AuditLogger
        from windows_agent.executor import ActionExecutor
        from windows_agent.file_manager import FileManager
        from windows_agent.permission_manager import PermissionManager
        from windows_agent.system_manager import SystemManager
        from windows_agent.window_manager import WindowManager

        # Windows normally places TEMP inside protected AppData.
        with tempfile.TemporaryDirectory(dir=Path.home(), prefix="spidey-test-") as workspace:
            root = Path(workspace).resolve()
            apps = ApplicationManager()
            win_mgr = WindowManager()
            file_mgr = FileManager(allowed_roots=[root])
            sys_mgr = SystemManager()
            perm = PermissionManager(confirmation_ttl_s=60.0, confirm_medium=True)
            audit = AuditLogger(log_path=root / "audit.jsonl")
            reg = ActionRegistry()
            planner = ActionPlanner(registry=reg)
            exe = ActionExecutor(
                registry=reg,
                permissions=perm,
                apps=apps,
                windows=win_mgr,
                files=file_mgr,
                system=sys_mgr,
                audit=audit,
            )

            # 1 & 2 & 3 & 4 & 22. Alias resolution, discovery, Chrome launch, missing app, launch failure
            self.assertEqual(apps.resolve_alias("Google Chrome"), "chrome")
            self.assertEqual(apps.resolve_alias("VS Code"), "vscode")
            discovered = apps.list_discovered()
            self.assertTrue(any(d["id"] == "notepad" for d in discovered))

            with (
                patch.object(apps, "discover_application", return_value=r"C:\Chrome\chrome.exe"),
                patch.object(apps, "is_running", return_value=False),
                patch("subprocess.Popen") as popen_mock,
            ):
                req, _ = planner.plan("Open Google Chrome", requested_by="chat")
                res = exe.execute_request(req)
                self.assertTrue(res.ok)
                self.assertEqual(res.status, "completed")
                popen_mock.assert_called_once()

            with patch.object(apps, "discover_application", return_value=None):
                req_miss, _ = planner.plan("Open Antigravity", requested_by="chat")
                res_miss = exe.execute_request(req_miss)
                self.assertFalse(res_miss.ok)
                self.assertEqual(res_miss.status, "failed")

            with (
                patch.object(apps, "discover_application", return_value=r"C:\Bad\app.exe"),
                patch("subprocess.Popen", side_effect=OSError("spawn failed")),
            ):
                req_fail, _ = planner.plan("Open Notepad", requested_by="chat")
                res_fail = exe.execute_request(req_fail)
                self.assertFalse(res_fail.ok)

            # 5 & 6. Window detection & focus
            with (
                patch.object(
                    win_mgr,
                    "list_windows",
                    return_value=[{"hwnd": 101, "title": "Google Chrome", "pid": 99}],
                ),
                patch.object(
                    win_mgr,
                    "focus_window",
                    return_value=(True, 'Switched to "Google Chrome".', {"hwnd": 101}),
                ),
            ):
                req_sw, _ = planner.plan("Switch to Chrome", requested_by="voice")
                res_sw = exe.execute_request(req_sw)
                self.assertTrue(res_sw.ok)

            # 7. Volume control validation
            ok_v, _, err_v = reg.validate("set_volume", {"level": 150})
            self.assertFalse(ok_v)
            self.assertIn("0 and 100", err_v)
            with patch.object(
                sys_mgr, "set_volume", return_value=(True, "Volume set to 50%.", {"level": 50})
            ):
                req_vol, _ = planner.plan("Set volume to 50 percent", requested_by="chat")
                self.assertTrue(exe.execute_request(req_vol).ok)

            # 8, 9, 10, 11, 12, 13. File search, mkdir confirm, traversal, unauthorized dir, overwrite, delete confirm
            sample = root / "hello.py"
            sample.write_text("print(1)", encoding="utf8")
            req_sf, _ = planner.plan("Find my latest Python file", requested_by="chat")
            res_sf = exe.execute_request(req_sf)
            self.assertTrue(res_sf.ok)
            self.assertIn(str(sample.resolve()), res_sf.data["files"])

            req_mk, _ = planner.plan("Create a folder called AI Projects", requested_by="chat")
            res_mk = exe.execute_request(req_mk)
            self.assertEqual(res_mk.status, "awaiting_confirmation")
            res_mk_done = exe.confirm_and_execute(res_mk.action_id, req_mk.parameters)
            self.assertTrue(res_mk_done.ok)
            self.assertTrue((root / "AI Projects").is_dir())

            ok_trav, _, _ = file_mgr.resolve_safe_path("..\\..\\Windows\\win.ini")
            self.assertFalse(ok_trav)
            ok_unauth, _, _ = file_mgr.resolve_safe_path(r"C:\Windows\System32\drivers\etc\hosts")
            self.assertFalse(ok_unauth)

            dst_existing = root / "copy.py"
            dst_existing.write_text("old", encoding="utf8")
            ok_ow, msg_ow, _ = file_mgr.copy_file(str(sample), str(dst_existing))
            self.assertFalse(ok_ow)
            self.assertIn("overwrite blocked", msg_ow.lower())

            req_del, _ = planner.plan(f"Delete file {sample}", requested_by="chat")
            res_del = exe.execute_request(req_del)
            self.assertEqual(res_del.status, "awaiting_confirmation")
            with patch.object(
                file_mgr, "delete_file", return_value=(True, "Moved to Recycle Bin.", {"recycled": True})
            ):
                res_del_ok = exe.confirm_and_execute(res_del.action_id, req_del.parameters)
                self.assertTrue(res_del_ok.ok)

            # 14. Blocked actions
            for bad_cmd in (
                "Disable Windows Defender antivirus",
                "Extract browser passwords",
                "Bypass Windows authentication",
            ):
                req_bad, _ = planner.plan(bad_cmd, requested_by="chat")
                res_bad = exe.execute_request(req_bad)
                self.assertFalse(res_bad.ok)
                self.assertEqual(res_bad.status, "blocked")

            # 15 & 16. Expired confirmation & parameter tampering rejection
            perm.confirmation_ttl_s = 0.01
            req_exp, _ = planner.plan("Create a folder called TempExp", requested_by="chat")
            res_exp = exe.execute_request(req_exp)
            _time.sleep(0.03)
            res_exp_fail = exe.confirm_and_execute(res_exp.action_id, req_exp.parameters)
            self.assertFalse(res_exp_fail.ok)
            self.assertIn("expired", res_exp_fail.message.lower())
            perm.confirmation_ttl_s = 60.0

            req_tamper, _ = planner.plan("Create a folder called SafeDir", requested_by="chat")
            res_tamper = exe.execute_request(req_tamper)
            res_tamper_fail = exe.confirm_and_execute(res_tamper.action_id, {"name": "EvilDir"})
            self.assertFalse(res_tamper_fail.ok)
            self.assertIn("do not match", res_tamper_fail.message.lower())

            # 17. Duplicate action prevention
            res_dup = exe.execute_request(req_sf)
            self.assertFalse(res_dup.ok)
            self.assertIn("Duplicate", res_dup.message)

            # 18. Voice action integration
            import numpy as np

            fake_stt = MagicMock()
            fake_stt.transcribe.return_value = TranscriptionResult(
                ok=True, text="Battery status", language="en"
            )
            fake_tts = MagicMock()
            v_agent = VoiceAgentStateMachine(
                brain=SpideyBrain(),
                config_store=VoiceConfigStore(config_path=root / "vc.json"),
                stt=fake_stt,
                tts=fake_tts,
                history_path=root / "vh.json",
                action_planner=planner,
                action_executor=exe,
            )
            with patch.object(
                sys_mgr,
                "get_battery",
                return_value=(True, "Battery is at 88% (charging).", {"percent": 88}),
            ):
                v_out = v_agent.handle_spoken_audio(np.ones(1600, dtype=np.float32), speak_response=True)
                self.assertTrue(v_out["ok"])
                self.assertEqual(v_out["provider"], "WindowsAgent")
                fake_tts.speak_blocking.assert_called_with("Battery is at 88% (charging).")

            # 19 & 20 & 21. Web chat integration, audit log, emergency stop
            self.assertGreaterEqual(len(audit.get_recent(20)), 5)
            perm.set_emergency_stop(True)
            req_emg, _ = planner.plan("Battery status", requested_by="chat")
            res_emg = exe.execute_request(req_emg)
            self.assertEqual(res_emg.status, "blocked")
            perm.set_emergency_stop(False)

        # Web chat HTTP /windows/status route
        srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            old_base = app.BASE
            app.BASE = f"http://127.0.0.1:{port}"
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/windows/status", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            wdata = json.loads(resp.read().decode())
            conn.close()
            self.assertIn("apps", wdata)
            self.assertIn("allowed_roots", wdata)
        finally:
            app.BASE = old_base
            srv.shutdown()
            srv.server_close()
