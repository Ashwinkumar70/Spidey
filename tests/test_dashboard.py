import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from ai.brain import SpideyBrain
from ai.gemini_provider import GeminiError, GeminiProvider
from ai.ollama_provider import OllamaProvider
from ai.openai_provider import OpenAIProvider
from ai.provider_manager import ProviderManager
from tests.support import WEB, isolated_dashboard


def setUpModule():
    global app
    app = isolated_dashboard()


class DashboardTests(unittest.TestCase):
    def test_local_dashboard_assets_match_server_routes(self):
        from html.parser import HTMLParser

        assets = set()

        class References(HTMLParser):
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "script" and attrs.get("src"):
                    assets.add(attrs["src"])
                if tag == "link" and attrs.get("rel") == "stylesheet":
                    assets.add(attrs["href"])

        References().feed((WEB / "index.html").read_text(encoding="utf8"))
        local = {url for url in assets if url.startswith("/")}
        # The microphone worklet loads from JavaScript after the page opens.
        self.assertEqual(local | {"/mic.js"}, set(app.STATIC_FILES))
        for path, _ in app.STATIC_FILES.values():
            self.assertTrue(path.is_file(), path)
            self.assertTrue(path.resolve().is_relative_to(WEB))

    def test_http_routes_and_security(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        port = srv.server_address[1]
        base_host = f"127.0.0.1:{port}"
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        offline = {"connected": False, "models": [], "has_model": False, "model": "qwen3:4b"}
        try:
            with (
                patch.object(app, "BASE", f"http://{base_host}"),
                patch.object(app, "KEY", ""),
                patch.object(app, "GEMINI_KEY", ""),
                patch.object(app.BRAIN.manager, "persist", False),
                patch.object(app.BRAIN.manager, "preferred_provider", "openai"),
                patch.object(app.BRAIN.manager, "mode", "cloud"),
                patch.object(app.BRAIN.manager.ollama, "check_health", return_value=offline),
            ):
                with opener.open(f"http://{base_host}/") as r:
                    self.assertEqual(r.status, 200)
                    html = r.read().decode("utf8")
                    self.assertIn("SPIDEY AI", html)
                    self.assertIn("Ashwin", html)

                with opener.open(f"http://{base_host}/status") as r:
                    self.assertEqual(r.status, 200)
                    status = json.loads(r.read().decode("utf8"))
                    self.assertTrue(status["ok"])
                    self.assertEqual(status["version"], "0.3")
                    self.assertEqual(status["status_label"], "OpenAI Cloud — Connection error")
                    self.assertFalse(status["connected"])

                for asset in (
                    "/styles.css",
                    "/three.min.js",
                    "/core.js",
                    "/markdown.js",
                    "/app.js",
                    "/mic.js",
                    "/live_voice.js",
                ):
                    with opener.open(f"http://{base_host}{asset}") as r:
                        self.assertEqual(r.status, 200)

                def dictate(raw, origin=app.BASE):
                    return opener.open(
                        urllib.request.Request(
                            app.BASE + "/voice/transcribe",
                            data=raw,
                            headers={"Content-Type": "application/octet-stream", "Origin": origin},
                        )
                    )

                with (
                    patch.object(app, "DICTATION") as stt,
                    patch.object(app.ORCHESTRATOR, "route") as route,
                ):
                    for raw, origin, expected in [
                        (bytes(3200), "https://example.org", 403),
                        (bytes(3201), app.BASE, 400),
                        (bytes(100), app.BASE, 400),
                    ]:
                        with self.assertRaises(urllib.error.HTTPError) as ctx:
                            dictate(raw, origin)
                        self.assertEqual(ctx.exception.code, expected)
                    stt.transcribe.assert_not_called()
                    from voice.stt_engine import TranscriptionResult

                    stt.transcribe.return_value = TranscriptionResult(True, "Open Notepad", "en")
                    with dictate(bytes(3200)) as r:
                        self.assertEqual(json.load(r)["text"], "Open Notepad")
                    self.assertEqual(stt.transcribe.call_args.args[0].size, 1600)
                    route.assert_not_called()

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(f"http://{base_host}/assistant.py")
                self.assertEqual(ctx.exception.code, 404)

                for endpoint in ("/ask", "/ask_stream"):
                    req = urllib.request.Request(
                        f"http://{base_host}{endpoint}",
                        data=json.dumps({"q": "hello", "lang": "en", "detail": False}).encode(),
                        headers={"Content-Type": "application/json", "Origin": f"http://{base_host}"},
                        method="POST",
                    )
                    with opener.open(req) as r:
                        self.assertEqual(r.status, 200)
                        self.assertIn("Hi Ashwin", r.read().decode("utf8"))

                def post(path, payload):
                    return opener.open(
                        urllib.request.Request(
                            f"http://{base_host}{path}",
                            data=json.dumps(payload).encode(),
                            headers={
                                "Content-Type": "application/json",
                                "Origin": f"http://{base_host}",
                            },
                        ),
                        timeout=5,
                    )

                for path, payload in (
                    ("/ask_stream", []),
                    ("/provider", {"model": "bad\nheader"}),
                    ("/voice/action", {"action": "set_startup", "enabled": "false"}),
                    ("/ask_stream", {"q": "a" * 12001}),
                ):
                    with self.assertRaises(urllib.error.HTTPError) as err:
                        post(path, payload)
                    self.assertEqual(err.exception.code, 400)

                with (
                    patch.object(app.BRAIN, "stream_reply", return_value=iter(["received"])) as stream,
                    patch.object(app.WINDOWS_PLANNER, "plan") as plan,
                ):
                    payload = {"q": "[Attached file: test.txt] " + "a" * 24000, "web_search": True}
                    with post("/ask_stream", payload) as response:
                        self.assertEqual(response.read(), b"received")
                    self.assertFalse(stream.call_args.kwargs["web_search"])
                    self.assertFalse(stream.call_args.kwargs["tools_enabled"])
                    plan.assert_not_called()

                prov_req = urllib.request.Request(
                    f"http://{base_host}/provider",
                    data=json.dumps({"provider": "ollama"}).encode(),
                    headers={"Content-Type": "application/json", "Origin": f"http://{base_host}"},
                    method="POST",
                )
                with opener.open(prov_req) as r:
                    self.assertEqual(r.status, 200)
                    prov_res = json.loads(r.read().decode("utf8"))
                    self.assertEqual(prov_res["preferred_provider"], "ollama")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_frontend_streaming_stability_and_reasoning_strip(self):
        app_js = (WEB / "js/app.js").read_text(encoding="utf8")
        md_js = (WEB / "js/markdown.js").read_text(encoding="utf8")
        styles_css = (WEB / "css/styles.css").read_text(encoding="utf8")
        core_js = (WEB / "js/core.js").read_text(encoding="utf8")

        # sendMessage appends new rows and updates only the active assistant bubble
        send_section = app_js.split("async function sendMessage", 1)[1].split(
            "function regenerateLast", 1
        )[0]
        self.assertNotIn("renderActiveConversation()", send_section)
        self.assertIn("buildMessageRow", send_section)
        self.assertIn("populateMessageBubble", send_section)
        self.assertIn("flushStreamDom", send_section)
        self.assertIn("requestAnimationFrame(flushStreamDom)", send_section)
        self.assertIn("if (!userScrolledUp)", send_section)
        self.assertIn("stripInternalReasoning", md_js)
        self.assertIn("overflow-anchor: auto", styles_css)
        self.assertIn("offsetParent !== null", core_js)

        # Brain also strips <think> and internal monologue
        brain = SpideyBrain()
        self.assertEqual(
            brain._strip_reasoning_tags("<think>plan</think>Final answer."), "Final answer."
        )
        self.assertEqual(
            brain._strip_reasoning_tags("Let me think about this.\n\nPython is a language."),
            "Python is a language.",
        )

    def test_two_provider_buttons_isolation_and_errors(self):
        # Verify UI has ONLY LOCAL and GEMINI CLOUD buttons in top-right corner
        html = (WEB / "index.html").read_text(encoding="utf8")
        self.assertIn('id="btn-provider-local"', html)
        self.assertIn('id="btn-provider-gemini"', html)
        self.assertNotIn('id="provider-panel"', html)

        # LOCAL selected -> never calls Gemini or OpenAI
        ol = OllamaProvider(default_model="qwen3:4b")
        gem = GeminiProvider(api_key="AQ.test-key", default_model="gemini-3.5-flash")
        oai = OpenAIProvider(api_key="sk-test")
        mgr = ProviderManager(
            ollama=ol,
            openai=oai,
            gemini=gem,
            preferred_provider="ollama",
            enable_ollama_fallback=False,
            persist=False,
        )
        brain = SpideyBrain(mgr)
        online_ol = {"connected": True, "models": ["qwen3:4b"], "has_model": True, "model": "qwen3:4b"}

        with (
            patch.object(ol, "check_health", return_value=online_ol),
            patch.object(ol, "stream_chat", return_value=iter(["Local answer."])),
            patch.object(
                gem, "stream_chat", side_effect=AssertionError("Gemini must not be called in LOCAL mode")
            ),
            patch.object(
                oai, "stream_chat", side_effect=AssertionError("OpenAI must not be called in LOCAL mode")
            ),
        ):
            out = "".join(brain.stream_reply("What is Python?"))
            self.assertEqual(out, "Local answer.")
            self.assertEqual(brain.last_provider, "Ollama")

        # Switch to GEMINI CLOUD -> never calls Ollama or OpenAI
        mgr.set_provider(provider="gemini")
        with (
            patch.object(gem, "stream_chat", return_value=iter(["Gemini answer."])),
            patch.object(
                ol,
                "stream_chat",
                side_effect=AssertionError("Ollama must not be called in GEMINI CLOUD mode"),
            ),
            patch.object(
                oai,
                "stream_chat",
                side_effect=AssertionError("OpenAI must not be called in GEMINI CLOUD mode"),
            ),
        ):
            out = "".join(brain.stream_reply("What is Python?"))
            self.assertEqual(out, "Gemini answer.")
            self.assertEqual(brain.last_provider, "Gemini")

        # Gemini invalid API key & quota exceeded errors (no silent switch)
        with patch.object(
            gem, "stream_chat", side_effect=GeminiError("bad key", "Authentication failed")
        ):
            out = "".join(brain.stream_reply("Hello"))
            self.assertIn("authentication failed", out.lower())

        with patch.object(gem, "stream_chat", side_effect=GeminiError("quota", "Quota exceeded")):
            out = "".join(brain.stream_reply("Hello"))
            self.assertIn("quota exceeded", out.lower())

    def test_markdown_code_block_highlighting_and_escaping(self):
        import subprocess

        js_path = (WEB / "js/markdown.js").resolve()
        node_script = r"""
const fs = require('fs');
const assert = require('assert');
const vm = require('vm');

const code = fs.readFileSync(process.argv[1], 'utf8');
const sandbox = { window: {} };
sandbox.window = sandbox;
vm.runInNewContext(code, sandbox);

const md = sandbox.SpideyMarkdown;
assert(md && typeof md.render === 'function');

function stripTags(html) {
  return html
    .replace(/<[^>]+>/g, '')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&');
}

// 1. Java comment + while + null + class keyword must not corrupt <span class="tok-...">
const javaMd = [
  '```java',
  '// Search for the key to be deleted',
  'class Node {',
  '    while (current != null && current.data != key) {',
  '        prev = current;',
  '        current = current.next;',
  '    }',
  '}',
  '```'
].join('\n');
const javaHtml = md.render(javaMd);
assert(javaHtml.includes('<span class="tok-com">// Search for the key to be deleted</span>'));
assert(javaHtml.includes('<span class="tok-kw">class</span>'));
assert(javaHtml.includes('<span class="tok-kw">while</span>'));
assert(!javaHtml.includes('<span <span'));
const javaPlain = stripTags(javaHtml.match(/<pre class="md-pre"><code>([\s\S]*?)<\/code><\/pre>/)[1]);
assert(!javaPlain.includes('class="tok-'));
assert(javaPlain.includes('// Search for the key to be deleted'));
assert(javaPlain.includes('current != null && current.data != key'));

// 2. Python
const pyHtml = md.render('```python\ndef greet(name):\n    print("Hello", name)\n```');
assert(pyHtml.includes('<span class="tok-kw">def</span>'));
assert(pyHtml.includes('<span class="tok-str">&quot;Hello&quot;</span>'));
assert(!stripTags(pyHtml).includes('class="tok-'));

// 3. JavaScript
const jsHtml = md.render('```javascript\nconst message = "Hello Spidey";\nconsole.log(message);\n```');
assert(jsHtml.includes('<span class="tok-kw">const</span>'));
assert(jsHtml.includes('<span class="tok-str">&quot;Hello Spidey&quot;</span>'));

// 4. HTML escaping & XSS prevention
const htmlMd = '```html\n<div class="container">\n    <h1>Hello</h1>\n</div>\n```';
const htmlOut = md.render(htmlMd);
assert(!htmlOut.includes('<div class="container">'));
assert(htmlOut.includes('&lt;div'));
assert(!stripTags(htmlOut).includes('class="tok-'));

const xssOut = md.render('<script>alert(1)</script>\n\nNormal **bold** text.');
assert(!xssOut.includes('<script>'));
assert(xssOut.includes('&lt;script&gt;'));
assert(xssOut.includes('<strong>bold</strong>'));

// 5. Streaming incomplete fence + multiple blocks
const streamMd = 'Intro text.\n\n```java\n// streaming comment\nint x = 10;\n```\n\n```python\n# second block\nx = 1';
const streamOut = md.render(streamMd);
assert(streamOut.includes('<p class="md-p">Intro text.</p>'));
assert(streamOut.includes('<span class="tok-com">// streaming comment</span>'));
assert(streamOut.includes('<span class="tok-com"># second block</span>'));
assert(!stripTags(streamOut).includes('class="tok-'));
"""
        proc = subprocess.run(
            ["node", "-e", node_script, str(js_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node markdown test failed: {proc.stderr}\n{proc.stdout}")
