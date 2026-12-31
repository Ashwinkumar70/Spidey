# Spidey

Spidey is a Windows assistant with a local web dashboard and a separate desktop voice listener. It supports English, Tamil and Tanglish, routes requests to Gemini, NVIDIA Nemotron or Ollama, and can perform approved desktop actions.

## Start on Windows

Use Python 3.11 with Tk. Run these commands in PowerShell from the project root.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

For cloud chat, fill in the appropriate API key in `.env`. For local chat, start Ollama and install `qwen3:4b`. The built-in clock works without a model.

| Component | Command |
| --- | --- |
| [Dashboard](http://127.0.0.1:8765/) | `.\.venv\Scripts\python.exe assistant.py` |
| Desktop voice, in a second terminal | `.\.venv\Scripts\python.exe spidey_voice.py` |

Try “What time is it?” in chat. For voice, say “Hey Spidey”, wait for the acknowledgement and ask your question. The first launch can download speech recognition models. See [voice setup](docs/guide.md#desktop-voice) for offline voices and microphone controls.

## Project layout

| Location | Responsibility |
| --- | --- |
| [assistant.py](assistant.py) | Loopback HTTP server and dashboard entry point |
| [spidey_voice.py](spidey_voice.py) | Desktop listener and floating waveform entry point |
| [ai/](ai/) | Request routing, planning, provider clients, memory and search |
| [agents/](agents/) | Chrome browser automation |
| [windows_agent/](windows_agent/) | Windows tools, permissions, confirmations and audit logs |
| [voice/](voice/) | Wake word, transcription, speech output and desktop UI |
| [web/](web/) | Dashboard HTML, CSS, JavaScript and third-party assets |
| [tests/](tests/) | Automated regression suites and opt-in smoke checks |
| [tools/](tools/) | Provider benchmark and local routing scores |
| [examples/android/](examples/android/) | Standalone mobile browser demo |
| [docs/guide.md](docs/guide.md) | Setup, commands, privacy controls and troubleshooting |

## Development

Install Node.js for the JavaScript checks. Run the regression suite from the project root.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
```

Run a single suite with `python -m unittest tests.test_voice` using the same environment. The [manual checks](docs/guide.md#checks) are separate because some need installed apps, local speech models, a microphone or network access.

Run `python -m tools.benchmark_providers` to compare configured models. Add `--apply` to update Auto routing. Cloud benchmarks consume API quota.

## Privacy

Keep the dashboard on loopback. Review [privacy and controls](docs/guide.md#privacy-and-controls) before enabling desktop automation. Auto can send prompts to more than one provider during fallback. For private requests choose Local and disable web search.

Keep API keys in `.env`. Git ignores local credentials, model scores, settings, history, task databases and audit logs. Only commit placeholder values in [.env.example](.env.example).
