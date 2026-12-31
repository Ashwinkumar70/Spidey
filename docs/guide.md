# Spidey user guide

[Back to the project](../README.md)

Run these commands from the repository root.

## Quick start in PowerShell
Use Python 3.11 with Tk and open PowerShell in the project folder.
For a new installation, run these commands once.

    py -3.11 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt

Start the dashboard with the same interpreter.

    .\.venv\Scripts\python.exe assistant.py

If you already installed the dependencies globally, use python assistant.py.
Open http://127.0.0.1:8765/ if the browser does not open automatically.
Keep the server on loopback. Stop it with Ctrl+C. The voice agent runs separately.

## Providers
For cloud access, copy .env.example to .env only if .env does not already
exist. Fill in the desired key and model. Restart after changing .env.
Gemini uses GEMINI_API_KEY and GEMINI_MODEL. OpenAI uses OPENAI_API_KEY
and OPENAI_MODEL. Pick a model your account can use. With no cloud keys
and no local selection, press Enter at the optional OpenAI prompt to skip.
Try "What time is it?" for a built-in response without a model.

For NVIDIA, create a key at https://build.nvidia.com and set NVIDIA_API_KEY
in .env. NVIDIA_MODEL defaults to nvidia/nemotron-3-nano-omni-30b-a3b-reasoning.
Restart Spidey and any standalone voice process, then use Test NVIDIA.

Auto ranks configured models by usable answers, breaking ties by median
completion time. Conversation and voice use the math, Tamil and Tanglish
scores. Complex text and agent planning use the logic and JSON plan scores.
Without measurements the defaults are Gemini for conversation and voice,
Nemotron for complex requests and Ollama as backup. Auto skips missing
keys and retries the next model on failure before any answer is shown.
Both clouds may receive the same request and context. A partial answer
is never continued by another model. Screen analysis uses only the
provider approved for that capture. Select Local to keep model inference
on this machine.

Run `python -m tools.benchmark_providers` to time five sample prompts per
configured provider without fallback. This uses API quota. To measure
only Nemotron, run python -m tools.benchmark_providers nvidia.
Add --apply to update spidey_scores.json for the tested models. This file
stores model names and aggregate scores, with no prompts or replies.
New model IDs ignore old scores. Hover over Auto to see provider order.

The dashboard offers Auto, NVIDIA, Gemini and Local. For Local, run
Ollama on 127.0.0.1:11434 and install the model with ollama pull qwen3:4b.
The last selection and model overrides live in spidey_config.json.
To use OpenAI, set provider to openai and mode to cloud in that file
with the dashboard stopped, then restart. Cloud status reflects key
configuration. A real request also requires network access and quota.

## Privacy and controls
Chat history and preferences live in browser storage. The selected provider
can receive the prompt, recent history, relevant memories and attached text.
Cloud requests can incur charges. The dashboard accepts text or code up
to 24,000 bytes. Attachments skip web search and Windows command planning.
When Web Search is on, relevant queries may go to DuckDuckGo, even with
a local model. Turn it off for private questions. Browser dictation may
send audio to the browser's speech service. Screen analysis can send a
capture to Gemini or NVIDIA after confirmation.

Settings manages memory, microphone, startup and Windows control. Review
allowed folders and confirmation settings before issuing commands. Emergency
Stop pauses new Windows actions in both processes. When the desktop listener
asks for approval, say "confirm action" in English immediately after the
prompt. Other replies cancel. Anyone within microphone range can respond.
Mute the listener when others are nearby. Chat approvals expire after 90 seconds.
Changes to Windows control persist in windows_agent/control_settings.json.
Keep .env, local settings, ai/user_profile.json, voice/voice_history.json
and windows_agent/audit_log.jsonl private. Git ignores these local files.

## Desktop voice
For offline neural speech, download the models once in PowerShell.

    .\.venv\Scripts\python.exe -m piper.download_voices --download-dir "$env:LOCALAPPDATA\Spidey\voices" en_US-lessac-medium en_US-ryan-medium ta_IN-google-medium

Spidey chooses English or Tamil from the text. Set the English voice under
Desktop Voice Agent. Select the default Spidey voice for browser Read aloud
to use the same models. Native speech is a fallback. Pronunciation of names,
mixed languages and technical words can vary.

In a second PowerShell window, use the same interpreter.

    .\.venv\Scripts\python.exe spidey_voice.py

Use --headless to omit the orb. Only one instance should run. Say
"Hey Spidey", wait for the acknowledgement, then speak a command.
The default wake detector uses local faster-whisper. The first use may
download the tiny model. For a custom wake model, optionally install
openwakeword and configure wake_model_path in voice/voice_config.json.
The listener picks up changes to mute, microphone and speech settings.
Restart it for provider, profile or orb changes. Windows startup runs
the voice process separately. Use Settings to manage launch at sign-in.

## Examples for chat with Tools enabled or the desktop voice agent
    Open Calculator and Paint
    Open Chrome and search for Python documentation
    Open YouTube and search for cooking lessons
    Open Word and type "Meeting notes"
    Open Excel and enter "Quarterly budget"
    Open PowerPoint and write "Project update"
    Open Calculator then list windows
    Create a folder called Projects in Downloads
    List files in Downloads
    Copy file "Downloads\report.pdf" to Desktop

Office commands require installed Windows desktop apps. Each creates an
unsaved document, cell A1 in a new workbook, or a text box on a new slide.
Use "then" to chain up to five simple low-risk steps. Ask separately for
text entry, searches and actions needing confirmation. The app runs with
your current Windows permissions and uses a defined action catalog.

## Informal speech and playlists

Try “Uh, can you open Calculator?” or “YouTube open panni search Python”.
For a named playlist, say “Open Apple Music and play my Melody Songs playlist”.
Spidey asks for the name if it is missing. Windows requests confirmation
before launching the app. Playback requires a matching visible library
entry and a verified playlist-specific Play button. Sign in to see synced
playlists. No catalog search runs if the playlist is missing.

## Window and app commands
Enable Tools in chat or use the desktop listener. To find a Start menu
entry use "list installed apps" or "list installed apps matching Clock".
Use "open Clock" and confirm the launch. Built-in aliases such as Notepad
and Calculator still use their direct launch commands.

    List windows
    Inspect Calculator
    In Calculator click Seven then click Plus then click Five then click Equals
    Read window Calculator
    Move mouse to Seven in Calculator
    In Calculator left click the Seven button
    In Editor click at 65, 40 then type Hi Ashwin into focused field
    Press the space key in Editor
    In Calculator press Tab
    In Editor type "meeting notes" into Search
    Run Task Manager as administrator

Use the exact control label from Inspect and a unique window title. You
can chain up to ten click, select, focus, type, scroll, right click, double
click, move mouse to and press steps in one window. Confirm the entire
sequence before execution. A failure stops later steps. Earlier actions
are not undone. Keys include Tab, Shift+Tab, arrows, Space, Enter, Escape,
Home, End, Page Up/Down, letters, digits, Backspace, Delete and Ctrl+A/C/F/N/O/S/Y/Z. Type requires an empty
non-password edit field. Read window lists accessible static text labels.
App and control names may be stored in local chat or voice history.
Do not put passwords or private keys in commands.

Use "left click" for a physical mouse click. "Click" by label uses the
Windows accessibility action. For coordinates, measure X right and Y down
from the top left of the window content, excluding the title bar. Inspect
shows the content dimensions. Check the preview before confirming. A
position can refer to different content after scrolling. Keep the window
visible and release modifier keys. Say "confirm action" or "cancel" after
the voice preview. Stop plan interrupts between steps.

Run `python -m tests.smoke.smoke_desktop` on an unlocked Windows desktop for a live
test. It moves the pointer, checks a temporary native window and restores
the cursor. It uses local synthesized voice samples and a simulated mic.

Custom-drawn controls, protected windows, elevated apps and other desktop
sessions may be inaccessible. Spidey stays at the current user's privilege
level. Administrator launch requests apply to one registered desktop
executable and require Windows approval. No UAC dialog is automated.

## Chat and voice tasks
Install Google Chrome and the packages in requirements.txt. Spidey uses
Playwright with an isolated Chrome session for YouTube. Each process owns
its own session. It does not reuse personal cookies. Try these requests.

    Open Google Chrome and go to YouTube.
    Search YouTube for Python for beginners.
    Play it.
    Open YouTube and search for Python for beginners and play it.
    Agent: open Calculator and check my battery.
    Show project status.
    Run Spidey tests.
    Task history.

YouTube commands use local parsing, the visible search field, standard
video results and a playback check. Search terms go to YouTube. The agent
waits for ads or uses a visible Skip button. Consent and sign-in prompts
need your attention. YouTube music requests are search-only. Say "play
my copy" after a search, or "play my copy of Evening Walk.mp3" to open
an MP3, WAV or MP4 in the Windows default app. Spidey searches the folders
allowed in Settings and asks for a filename if multiple files match.
The Windows player controls whether playback starts. Results may vary by
region. A follow-up in the same conversation can reuse the search phrase
for 150 seconds. Say the wake phrase again for a new command. When Spidey
asks for a missing search term, the desktop listener waits for one answer.

Start a goal with "Agent" to use the selected model. A cloud provider
receives the goal. Review the numbered steps before confirming. The model
can propose up to five supported actions involving known apps, windows,
file search, battery, system info, Git status and YouTube. Each step goes
through Windows permissions. A failure stops the remaining steps. Stop
does not undo completed steps. Project tests require separate confirmation.
Commands run as the current Windows user with fixed arguments.

The local ai/tasks.sqlite3 journal keeps up to 200 task events including
tool, channel, duration and status. Chat, voice and audit logs are separate
and may contain the request. Emergency Stop pauses Windows actions.

## Tamil and Tanglish search
In Voice Settings, enter comma-separated names and titles under Local
voice search names. Add both spellings when useful, such as Kurumugil,
குறுமுகில். These hints are stored in voice/voice_config.json on this PC.
The desktop listener and the Local Whisper chat microphone use these
settings. YouTube receives the search phrase when you submit the request.

Select Local Whisper under Settings > Chat microphone. This is the default
for new profiles. Existing browser language choices are preserved. Click
the mic to start. Pause, click again to finish, or press Escape to cancel.
Recording ends after 20 seconds. Review the editable draft before sending.
This mode sends audio only to the loopback server and does not save it.
Browser speech options use a separate speech service. The chat microphone
is independent of the background wake listener.

Run `python -m tests.smoke.smoke_dictation` to check the chat microphone with a synthetic
command in Chrome. This requires a cached Whisper tiny model, default Auto
language and Kurumugil in the local search names. It skips physical devices.

    Search YouTube for Kurumugil Video Song
    YouTube la Kurumugil Video Song search pannu
    யூடியூபில் குறுமுகில் பாடல் தேடு

Auto mode can misidentify short Tamil phrases. Try Tamil for commands
spoken entirely in Tamil. Recognition varies with the speaker and model.

## Live voice conversations
Click the waveform next to the chat microphone to begin. Allow microphone
access and wait for "Listening". Speech is sent automatically after about
0.7 seconds of silence. This mode uses local Whisper and Piper. Text is
processed like a chat message, including the selected provider, chat
history, web search and Windows tools settings. A cloud provider may
receive transcripts. Disable tools if you want conversation only.

Speak over a reply or click Interrupt to stop it and keep listening.
Say "stop listening" or use End voice or Escape to release the mic.
Changing tabs, opening settings or three minutes of inactivity also
ends the session. The 20-second limit applies to each utterance.
Longer recordings are discarded. Review desktop confirmation cards
in chat. Interruption cannot undo a completed action. Use headphones
if the assistant picks up its own voice. This session is independent
of the desktop wake listener. Pause that listener to avoid overlap.

Run `python -m tests.smoke.smoke_conversation` for an isolated Chrome test using
synthesized speech, real local recognition and speech output, a controlled
streaming response, and a built-in clock turn. No physical mic is needed.

## Checks
Run `python -B -m unittest discover -s tests` with the dependencies installed. Node.js on PATH
is needed for JavaScript tests. Tests use simulated cloud responses and
temporary settings. For physical audio, use Test Microphone and Test Speaker
in Settings. Check Windows microphone access and the default output device.

Run `python -m tests.smoke.smoke_youtube` for the live browser test. It needs a cached
Whisper tiny model, local Piper voice and internet access. It opens Chrome,
plays tutorial videos and may play ads. It exercises the chat HTTP handler,
feeds synthesized audio into the voice handler and renders the response
to memory. It closes the test browser. It does not test physical audio
devices or wake detection.

Run `python -m tests.smoke.smoke_wake` to test local wake recognition with synthesized
speech. It uses cached Whisper tiny and Piper voices, without opening the
microphone or running desktop commands. The Whisper listener waits for
the configured pause before interpreting a command. Start the sentence
with "Hey Spidey" and finish within about 11 seconds. A clipped recording
is discarded. If speech recognition is unreliable, say "Hey Spidey" alone,
wait for "I'm listening", then give the command. Check the listener status
under Voice settings. The dashboard and desktop listener run separately.

Run `python -m tests.smoke.smoke_spoken_requests` to evaluate informal
commands with Whisper Base and Piper. For the waveform test, stop the
desktop listener and run python -m tests.smoke.smoke_voice_wave.
This plays a spoken response. Add --live to use physical microphone input.

## Android
[The Android demo](../examples/android/index.html) is a separate browser demo. Enter one temporary name and
phone number, preview a call request and verify the number before opening
the dialer. YouTube searches open an external website. This demo does not
connect to the Windows assistant or read the device address book.
