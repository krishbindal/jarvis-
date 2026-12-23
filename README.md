# JARVIS-X — Windows desktop assistant

A Python 3.11 Windows desktop-assistant prototype combining PySide6 UI, offline Vosk speech recognition, optional cloud AI, local Ollama, desktop tools, persistent SQLite memory, and opt-in background services.

[Measured acceptance results](docs/ACCEPTANCE-f86a597.md) cover offline speech, local planning, permissions, desktop startup and live service fixtures. Physical Windows, microphone and speaker acceptance remains open.

[Feature guide and priorities](docs/FEATURE_GUIDE.md) lists working commands, prerequisites, current limitations and the most useful next changes.

[Comparison with OpenJarvis](docs/OPENJARVIS_COMPARISON.md) covers 62 topics, the pinned source inventory, and [the adapted Apache-2.0 components](third_party/openjarvis/README.md).

## Try local tools and AI

- Type `calculate sqrt(81) + 2^3` and expect `Result = 17.0`. Try `calculate 1+2 then calculate 4*5` for two answers. The calculator accepts short real-number expressions without Python execution or an AI provider. Use `^` for powers, `%` for remainder and radians for trigonometry.
- Type `file conversions` to see supported formats on this computer. Type `open Instagram` to request the registered Windows app. Check the approval details and verify the window yourself.
- General chat and planning need a model. For local AI, start Ollama and run `ollama list`. To download the default model, run `ollama pull llama3`. To use another installed tag, set `MODEL_NAME` to its exact name. The Windows kit ignores `.env`. In a Command Prompt opened in the extracted update folder, run `set "MODEL_NAME=qwen2.5:1.5b"` followed by `"Start JARVIS.cmd"` if that tag is installed. This setting lasts for that console session.

The Windows test launcher sets `JARVIS_MODEL_MODE=local` and allows 12 seconds for a local planning request within the 15-second agent dispatch budget. Source installs default to `configured`, which allows configured cloud AI providers. Set `JARVIS_MODEL_MODE=local` in your source installation's `.env` and restart to limit built-in AI to local Ollama and disable cloud speech, vision and clipboard sharing. JARVIS checks installed tags and rejects advertised remote models in this mode. Verify your Ollama server and model configuration independently. This switch does not disable web access, downloads, external tools or integrations.

Pattern-based filtering reduces credential exposure in selected logs, new conversation records, note searches and provider prompts. It can miss secrets. Keep credentials out of commands and notes. Earlier files and databases are unchanged.

## New dashboard commands

Enter one command at a time. Use **Show Details** to inspect the exact text before approving an action.

| Try this | What you should see |
| --- | --- |
| `AI status` | The selected Ollama tag and up to 12 installed local tags. A tag listing does not test inference. |
| `Use local model qwen2.5:1.5b` | In local mode, confirm an installed tag from AI status. The selection lasts until exit. No automatic download or provider change. |
| `Skill permissions` | Review the 12 registered skills and their capabilities. Use `Disable skill music` or `Enable skill music` to change session access after confirmation. |
| `Research solar energy` | Approve sending the topic to Wikipedia, Crossref and OpenAlex. Compare excerpts and publication links. |
| `Verify DOI 10.1038/s41467-023-41971-7` | Compare the exact DOI, title and year in Crossref and OpenAlex. Review partial results or disagreements. |
| `Show source 1` | Display the first record and its available Wikipedia introduction or abstract. |
| `Check claim Solar energy can supply electricity.` | Search the last source list locally. Compare the quoted wording and links. |
| `Clear research` | Forget the current list for this input channel. Earlier dashboard output remains visible. |
| `Use reasoning model TAG` | In local mode, substitute an installed tag from AI status. `Clear reasoning model` restores single-model chat. |
| `Save reminder every 30 minutes to stretch` | Confirm a repeating dashboard message. Use `Pause saved reminder 1`, `Resume saved reminder 1` or `Cancel saved reminder 1` with its ID. |
| `Remember project: Atlas` | Confirm a new local entry. Repeat with a different value to review the previous and proposed values. |
| `List memories`, `Recall memory project`, `Forget memory project` | List keys, read a value or confirm deletion of that exact entry. |
| `Show my preferences`, `Recall preference user_name`, `Forget preference user_name` | Inspect or remove a learned preference, such as a name learned from “Call me Robin”. |
| `Save reminder in 10 minutes to review the build` | Confirm a one-time dashboard message. Use `List saved reminders` and `Cancel saved reminder 1` with the displayed number. |
| `Weather in London, GB` | Approve an Open-Meteo lookup for a city and two-letter country code. Results show an estimate, UTC timestamp, metric units and a source link. |
| `What is the capital of France?` | Review the provider and query. Quick search displays up to three linked snippets. Check the original pages before trusting an answer. |

Standalone research, DOI, skill settings, local memory, saved reminders, model settings and current weather commands bypass conversation history and model planning. Their results appear on screen. Recognized offline requests bypass cloud transcription. Misheard audio may still leave the computer when cloud recognition is enabled. Use text for private entries. SQLite data is unencrypted. Local memories stay separate from learned preferences, which can be included in model context. Removing a value leaves earlier conversations and backups intact.

Saved reminders support one-time delays of 1 second to 7 days, repeating intervals of 1 minute to 7 days and up to 32 pending entries. Missed intervals produce one alert on return. Resume waits one full interval. Days mean 24 hours, so wall-clock time can shift at daylight saving changes. They appear in the visible dashboard when due or after reopening. They never execute commands or speak. A crash after a reminder is claimed but before rendering could lose the alert. Ordinary spoken timers still end on exit.

Weather uses [Open-Meteo](https://open-meteo.com/) with [GeoNames](https://www.geonames.org/) location data. The service receives the city and matching coordinates after approval. Review [usage terms](https://open-meteo.com/en/terms) before commercial deployment. Ambiguous locations and stale responses return no estimate. Quick search uses DuckDuckGo where its Python package is installed, otherwise the keyless You.com endpoint. Providers can rate-limit requests. Quick search can enter ordinary conversation history. Browser tools and research skills have separate permission paths.

### Skill and model settings

JARVIS imports registered built-ins only. A Python file dropped into `skills/` no longer becomes a plugin. Each [skill declaration](core/skill_policy.py) covers its whole entry point, including alternate modes. Blocking any required capability blocks that skill. Confirmation dialogs and other opt-ins still apply. To restrict future sessions, set either or both variables before launching, or use the source installation's `.env`. The Windows kit accepts these two settings from the process environment.

```ini
JARVIS_BLOCK_SKILLS=music,automation
JARVIS_BLOCK_SKILL_CAPABILITIES=shell:execute,screen:share
```

Unknown entries block all skill calls until corrected and restarted. A session command cannot override startup restrictions. These checks cover registered skills. They do not sandbox Python, stop an already running operation or control other tools like quick search, file commands, cloud speech or MCP.

The optional reasoning tag applies to local conversational answers. A heuristic scores length, code, math, reasoning and multi-part prompts. Scores of 0.30 or higher select the approved reasoning tag. The dashboard reports the model used. If the tag disappears or its advertised digest changes, JARVIS uses the primary tag and indicates fallback. Tool planning stays on the primary tag. Select models you trust and can run within the local timeout.

Research sends only the approved topic or identifier as query data to the displayed services. Indexes may also return abstracts. Follow the links to inspect the original studies before relying on their claims. Provider rate limits, timeouts and unsupported identifiers can leave partial coverage. The source list combines records by DOI, so two indexes describing one paper count as one link.

## Guided Windows hardware test

On Windows 10 or 11 x64, extract the full project ZIP and double-click
`Install Windows Test.cmd`. Use a fresh copy. The installer uses a verified uv
0.14.0 archive to install private Python 3.11, then installs the constrained
project requirements and verifies the small English Vosk model. Internet is
required. It creates a new folder under `%LOCALAPPDATA%\JarvisTest` and a
**JARVIS Hardware Test** folder on the Windows Desktop. Existing folders stay intact.
No administrator access, startup task or API key is needed.

Close the full assistant before testing. Use **Test microphone.cmd** in the
extracted update folder to run the new tests with your existing installation.
Fresh installs can also use **Start tests.cmd**. Select an input number or
type **D** for the system default. Choose **1** for a format check, **8** for
five seconds of signal levels, **2** for six prompted phrases and **5** to
check speaker playback. Choose the same microphone for each check.
For option **8**, type **yes** when asked and speak normally after the cue.
A detected signal can be background sound. Only the prompted trials score
recognition. Empty confirmation cancels capture. No decline counts as a trial. For a full session use **3** in quiet surroundings and **4** with
background noise. Type YES for capture, then press Enter before each phrase
and wait for the cue. The microphone stays open until that session ends.
Option **7** monitors idle input for 30 minutes with wake detection disabled.
It requires 95–105% of nominal frames, no gap over two seconds, no queue
drops or reported input overflows, and clean shutdown. It does not score speech.
Use **6** to open the timestamped JSON reports. The tests have no tool dispatcher
and save no recordings. Review reports before sharing. If input fails, enable
microphone access for desktop apps and select your default devices in Windows Sound settings.

**Open JARVIS.cmd** launches the real app separately. Use TALK for voice input.
Use **Change mic** to release a working input before choosing another one.
If the input stops sending frames for over two seconds, JARVIS disables TALK,
discards the pending capture and offers a retry. Silent frames still count
as input. If the input stream fails, check microphone privacy and the default input,
then pick your microphone from the list and select **Retry mic**. Try the
Windows WASAPI entry for your own microphone if the system default fails.
The list includes alternative drivers for the same hardware. JARVIS opens only
the selected input. Restart after connecting a new device. This kit uses
manual TALK activation and skips loading optional wake-word models.
If an older Desktop launcher silently closes after lowercase `yes`, type `YES`
or use **Start JARVIS.cmd** from the latest extracted project. That launcher
runs the updated dashboard from the extracted folder using the installed
Python, model and working directory. Keep the entire folder together and
use this launcher each time. The old shortcut still runs the original code.
Close the old app first. It accepts `yes`, `YES` or `y`. Blank input cancels.
If startup fails, check the adjacent `Results` folder for a `startup-*.json`
report containing the last startup stage, error category and process exit code.
The app can perform actions and keep local history. Automatic wake models, browser
binaries and external service credentials are separate from the hardware tests.
To uninstall, close the app and remove the two folders listed in the Desktop
folder's `Read me.txt`.

## Find local files

Try `search file "Trip and Family" in Documents`, `find file report.pdf` or `list files in Downloads`. Quote names with words like "and", "in" or "to". Explicit file commands use the local file handler and skip browser search and AI planning. Their results may still be saved in local history. Generic `search` without `file` can use a web service.

The search compares literal filename fragments case-insensitively. It searches existing configured roots (Downloads, Desktop and Documents by default) or the specified allowed folder. It skips links during traversal. At 25 matches, 20,000 examined entries, a ten-second time budget or an inaccessible subfolder, results are labeled incomplete. Select a narrower folder to continue. Stop is checked between filesystem operations.

## Convert local files

Select **Convert file** in the dashboard, choose the source and output format, then review the filled command and select **Run Task**. Confirm the file and destination. JARVIS saves a new file beside the original with a numbered suffix when necessary. Type `file conversions` to see examples and missing local dependencies.

| Source | Available outputs |
| --- | --- |
| Single PNG, JPEG, BMP, TIFF, WebP or GIF image up to 30 megapixels | PNG, JPG, BMP, WebP or PDF |
| UTF-8 plain text up to 1 MB | PDF |
| Unencrypted PDF with selectable text | TXT, up to 300 pages and 2 million characters |
| WAV, FLAC, OGG, Opus, M4A, AAC, MP4, MOV, MKV, WebM or AVI | MP3 when FFmpeg is installed |

For a subset of a PDF, select **Convert file → TXT (selected pages)** or type `Extract pages 1,3-5 from "C:\Work\Report.pdf" to TXT`. Check the path and page list before approving. Page numbers start at 1 and refer to the physical order of the pages. Overlapping ranges are extracted once in document order. Invalid ranges fail the entire request. Files with protected credential names are excluded from conversion.

Try `Convert "C:\Photos\Trip and Family.png" to JPG`. Image and document inputs are limited to 64 MB. White replaces transparency in JPG, BMP and PDF. PDF extraction returns plain text and can lose layout. Scans need OCR. Office documents and animated images are unsupported. Text conversions use the existing Qt installation in a separate process with a 45-second timeout. File publication uses hard links, so use a local drive that supports them, such as NTFS.

## Desktop automation
The router handles known actions and shortcuts first. Ambiguous instructions may reach an AI planner. A failed step stops the sequence. The UI distinguishes a request to launch a browser from evidence that a page loaded.

Try `open Downloads`, `open YouTube`, `open GitHub in Google Chrome` or `open https://example.org/Guide in Firefox`. When a browser is selected explicitly or inherited from context, JARVIS stops if it cannot use that browser. It no longer silently switches to the Windows default. A request without a selected browser uses the system handler.

On Windows, named URL launches use standard Chrome, Edge, Firefox, Brave and Opera paths. Review the executable and destination before approving. Portable or custom installations may require a different browser. `Open Instagram` has its own Windows app route. `Open Instagram website` and `Open Instagram in Chrome` explicitly request web access.

For exact keyboard input, use straight quotes, for example `Type "Maple  17 and then open Notepad"`. If the dashboard has focus, select the destination window within eight seconds. Check the window and text in the approval dialog, choose Yes, then return to that window within five seconds. JARVIS checks the native window before each character and stops if it detects a focus change. Select the intended field before approving. A connector after the closing quote starts the next command. The keyboard backend accepts printable ASCII, tabs and newlines. It rejects unsupported characters before sending input.

Use `Press Ctrl+S`, `Press the Escape key` or `Press Shift+Home` to request a shortcut without a model call. These commands use the same window selection and approval dialog. Check the displayed shortcut and destination before choosing Yes. JARVIS validates the entire chord before sending its first key and attempts to release each started key if Stop or a focus change interrupts the chord. A successful dispatch confirms delivery to the keyboard backend. The destination app may handle the shortcut differently.


On Windows, use exact Start Menu names or supported aliases such as `VS Code` and `Edge`. A shortcut requires approval of the resolved `.lnk` path. Check its origin before approving. Missing or ambiguous names require a fresh command. Notepad, Calculator, Paint, Task Manager and Explorer can use their native system locations.

For a local file, give an absolute path. Quote paths containing connectors such as “and”, for example `Open "C:\Work\Notes and Drafts.txt" in VS Code`. If the specified editor fails, JARVIS leaves the file closed. Network share paths and alternate data streams are unsupported for local launch.

To open a case-sensitive link, give the full address, for example `Open https://example.org/ProjectA?Key=Maple in Firefox`. The path and query reach the browser with their original spelling.

## Optional background assistance

`JARVIS_ENABLE_PROACTIVE=1` enables suggestions. Screen-based suggestions are display-only. Dispatch of a suggestion based on system metrics also requires `JARVIS_ENABLE_AUTONOMY=1` and uses normal command and approval checks. Stop discards an outstanding proactive observation.

With autonomy enabled, the habit observer records foreground process changes and periodic resource metrics. It no longer stores command bodies or window titles in those observations. An unchanged foreground process cannot create new routine occurrences on each poll. Separate conversation history, explicitly enabled clipboard and screen features, and old records still have their own privacy implications.

`Remind me in 5 minutes to check the build` creates a session timer. Closing the app cancels it. The background engine can process separately stored schedules, but the dashboard does not create persistent recurring jobs. A scheduled app launch is recorded as completed only when a matching foreground process is observed. A queued command or an accepted launch without that observation stays unverified for one-off jobs. A recurring job keeps its schedule after dispatch. Denied launches do not retry with a different handler.

## Conversation history

The command planner can receive up to five recent human turns and three matching past requests. Older indexed file copies are ignored and remain in SQLite.

Self-reflection now returns suggestions on request. It no longer runs every ten commands or writes generated rules into future prompts. Existing generated rules remain in SQLite and are ignored. To teach a name directly, say “Call me Krish” or “My name is Krish”.

Ask “What did I just ask?”, “What was your last reply?” or “What happened to my last command?” by text or voice. JARVIS reads the last saved request from local SQLite, including after a restart. The outcome comes from the stored status. Older entries may have only transcript text. A recall question leaves the original turn available for the next question. The interface displays the transcript and the speech engine receives a short acknowledgment.

Questions such as “Compare HTTP and HTTPS” and “Explain how to stop playback” keep the whole topic together. Asking about a desktop command sends an explanation request to the conversational model. Explicit requests such as “Describe my screen” and “Summarize this page https://example.org/Guide” use their observation handlers.

After an AI explanation, ask “Give me an example” or “What did you mean by that?” on the same text or voice channel. This sends the previous question and answer to the configured conversational provider. If the last human turn was a tool action or the relevant history is missing, JARVIS asks which topic to explain.

## Local note search

1. Create a dedicated folder such as `~/Documents/JarvisNotes`. Place up to 64 UTF-8 `.txt` or `.md` notes directly inside, each up to 64 KiB. Keep private credentials out of this folder.
2. Set `JARVIS_ENABLE_KNOWLEDGE_INDEXER=1` in `.env` and restart. Set `JARVIS_KNOWLEDGE_DIR` if using a different folder. **Migration** — older versions recursively scanned Documents and the working directory. Move only intended notes into the dedicated folder.
3. Say or type “Search my notes for maple”. Literal search works without Ollama. The display shows up to three current excerpts with filenames and starting line numbers. When the first voice phrase has no literal match, a close alternate transcription may match instead. The display identifies that phrase.

For optional similarity search, install Ollama and run `ollama pull nomic-embed-text`. The hourly background indexer sends chunks to the local Ollama embedding endpoint and stores filenames, SHA-256 hashes and vectors in SQLite. Similarity search runs only if literal search finds nothing. Related passages are suggestions. The worker rechecks file contents before returning excerpts. Missing, changed or unreadable files cannot supply stale cached text.

Note search bypasses the command planner and leaves excerpts out of chat history and speech. An offline-recognized note request bypasses cloud transcription. Other audio may still be uploaded if cloud transcription is enabled. Disabling indexing turns off note search and leaves the cache on disk.

## Folder Structure
- `core/` – application orchestration and startup sequence
- `triggers/` – activation inputs (double-clap detector)
- `ui/` – PySide6 frontend
- `brain/` – AI planning, provider selection and research
- `executor/` – desktop, file and workflow execution
- `memory/` – local SQLite history, embeddings and retrieval
- `utils/` – shared helpers
- `main.py` – entrypoint
- `requirements.txt` – runtime dependencies

## Installation (Windows, Python 3.11 x64)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe main.py --doctor
.\.venv\Scripts\python.exe main.py
```

The UI opens immediately. To wait for a double clap, use `python main.py --wait-for-clap`. For voice, provision an English Vosk model in `voice/model`; to enable OpenWakeWord, provision a supported wake model separately. `TALK` activates voice capture when the microphone and Vosk are ready. The startup MP3 is optional and not included in this repository.

## AI configuration and privacy

- Groq and Gemini require API keys configured locally in `.env`; Ollama needs a running local server and model.
- Default Gemini model: `GEMINI_MODEL=gemini-3.5-flash`. The vision model defaults to the same ID; override with `JARVIS_VISION_MODEL`. Model availability and quotas depend on your account; verify using the official models API. No live cloud API test is performed by CI.
- Background screenshots, clipboard monitoring, file sorting, autonomy, and MCP subprocesses are disabled by default. Opt in only when you understand the data accessed.
- Cloud audio STT is off by default even if an API key exists; it requires JARVIS_ALLOW_CLOUD_STT=1. Vision and clipboard cloud sharing also require separate opt-ins.
- Model-generated code execution is disabled unless **both** `JARVIS_ALLOW_CODE_EXECUTION=1` and `JARVIS_ALLOW_MODEL_CODE_EXECUTION=1`. This is NOT a security sandbox; generated scripts still have your OS user permissions.
- Generated skill proposals are disabled by default (`JARVIS_ENABLE_SKILL_GENERATION=0`). If enabled, review the outbound model prompt and then approve the returned source separately. Drafts stay in `data/generated_skills_pending/*.py.pending` for manual review. JARVIS never imports them automatically.
- Per-action UI confirmations are implemented for identified high-impact paths; more comprehensive capability enforcement and a proven emergency stop across subprocesses remain tracked in issue #17. Do not give Jarvis administrator privileges.

## What the automated tests actually check

GitHub Actions runs Python compilation, dependency installation, unit tests on Windows, and an optional MCP echo/subprocess integration test on Windows and Ubuntu. These tests do **not** validate a live microphone, speaker, actual AI API keys, real desktop interactions or performance on a specific laptop. Check the Actions page for the exact number of passing tests and skipped tests for your latest commit.

## Customizing the Startup Sound
Place your track at `assets/sounds/startup.mp3`. Playback is blocking to keep the cinematic sequence intact.

## Notes
- Clap detection uses an amplitude threshold; if your environment is noisy, tune `clap_threshold`, `max_gap_s`, and `cooldown_s` in `triggers/clap_detector.py`.
- The detector now auto-calibrates ambient noise for the first two seconds, looks for two distinct peaks 0.5–1.0s apart, ignores continuous noise, and enforces a ~2.5s cooldown after a trigger.

## Windows reliability quick start

Use 64-bit Python 3.11. From the repository folder in PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe main.py --doctor
.\.venv\Scripts\python.exe main.py
```

Jarvis opens the desktop UI immediately so text commands work without a microphone. Run `python main.py --wait-for-clap` to wait for a double clap instead. Install a compatible English Vosk recognition model at `voice/model` (or set `VOICE_MODEL_PATH` in `.env`) for voice input. The **TALK** button offers manual voice activation when wake-word detection is unavailable. Some browser automation features additionally require `python -m playwright install chromium`.

Jarvis will **not register Windows startup automatically**. To opt in: `python main.py --install-autostart`. To remove that entry: `python main.py --remove-autostart`.

AI answers require a running Ollama instance with the `MODEL_NAME` model (default `llama3`), or an API key configured for a supported cloud provider. The UI and built-in commands can still be tested without those AI services.

For local agent planning, start Ollama, run `ollama pull llama3`, then run
`python -m scripts.evaluate_agent_planner` from the repository root. To use a
smaller model, pull it and set `MODEL_NAME` to its tag in `.env`. On a slow
CPU, `JARVIS_LOCAL_PLANNER_TIMEOUT` controls each local planning request, including structured automation and the JSON compatibility retry
(default 8 seconds) and `JARVIS_AGENT_DISPATCH_BUDGET` controls the deadline
for starting tools (default 15 seconds). Restart JARVIS after changing them.
The release checklist includes measured results for 45 and 60 seconds,
respectively. [Local planner evaluation](docs/RELEASE_READINESS.md#agent-planning-evaluation)

To evaluate complete automation plans locally, clear the Groq and Gemini keys,
start Ollama with the configured model and run `python -m scripts.evaluate_automation_plans`.
The benchmark checks each requested action and its position in the sequence.
No desktop tools run during this evaluation. [Recorded results](docs/evaluations/automation-complete-plans-2026-12-11.json)

Background vision, proactive/autonomous monitoring, file organization, knowledge indexing, the sentinel, system monitoring, and MCP subprocesses are **disabled by default**. Enable individual `JARVIS_ENABLE_*` flags in `.env` when you want the respective behavior. The file organizer automatically moves newly created files on Desktop/Downloads. Vision can send screenshots to cloud providers; use it only with explicit intent.

Use `python main.py --doctor` for a dependency and AI setup overview. Logs are in `assets/logs/jarvis.log`. Full microphone, speaker, graphical automation, and Windows integrations must be verified on a Windows PC.

### Voice reliability and model setup

Opening the app or double-clapping starts the dashboard without starting a command recording. If clap detection cannot open the microphone or loses its stream, the dashboard opens for text input. The indicator above the command field shows microphone availability, listening, and cloud upload status. TALK is disabled while recording and when the audio input is unavailable. With an active stream, local wake detection can still process microphone frames between commands.

When cloud recognition is enabled, JARVIS waits up to 750 ms for a visible dashboard to display a Groq upload notice. If the dashboard is hidden, minimized or unresponsive at that check, JARVIS keeps the local transcript. The indicator informs you of an upload. It does not ask for per-clip approval.

The microphone callback now queues frames to a bounded worker; wake-word inference, Vosk and notifications run outside the real-time audio callback. TALK or an accepted wake word starts a seven-second command window. When JARVIS asks which application you meant, activate TALK again and say its name. A short reply such as “calculator” can answer the pending voice question for up to two minutes. A second wake during capture leaves the current utterance intact.

During active capture, say “stop”, “cancel” or “abort” to request cancellation, or “quiet” to interrupt speech only. Recognized local controls bypass cloud transcription. For a short ambiguous phrase, a close Vosk alternative can trigger an interruption. Recognition can still miss a word or interrupt by mistake. Use the Stop button for a direct request. A new activation after capture ends, Stop or shutdown invalidates pending transcription results. A pending upload may still finish. Only one cloud transcription can run at a time, so later captures can fall back to local recognition.

Spoken replies use an installed Windows system voice by default. On other platforms, install an FFmpeg build with the Flite filter (`ffmpeg -filters` lists available filters). Run `python -m scripts.diagnose_voice` to play a sample through the configured output device. The dashboard keeps the text reply visible if speech is unavailable.

Set `JARVIS_ALLOW_CLOUD_TTS=1` in `.env` and restart JARVIS to use Microsoft Edge TTS. This sends the text to be spoken to Microsoft. A failed or timed-out cloud synthesis request falls back to the local voice. The dashboard displays speech recognition and speech output permissions separately.

The dashboard Stop button interrupts active speech and clears waiting utterances. One worker handles playback. If more than eight messages are waiting, the oldest pending message is dropped. A new request can speak after Stop.


The conversational `WAKE_WORD` and the separately configured OpenWakeWord `WAKE_MODEL_NAME` (default `hey jarvis`) are different settings. Jarvis **does not download wake models on startup**. Provision them once, after installing requirements:

```powershell
.\.venv\Scripts\python.exe -c "import openwakeword; openwakeword.utils.download_models()"
```

Also install a Vosk English recognition model in the folder selected by `VOICE_MODEL_PATH` (default `voice/model`). Voice is unavailable until that Vosk model exists; the text UI can still be used. Run `python main.py --doctor` to inspect dependencies and configuration.

CI includes a Windows Python 3.11 dependency installation and unit-test job. It does not validate microphone hardware, wake-word accuracy, speakers, or actual desktop automation; test those on the target Windows machine before a release.

### Optional MCP integration and execution security

The MCP hub is **disabled by default**. Install its separate dependency only if needed:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-mcp.txt
```

Set `JARVIS_ENABLE_MCP_HUB=1` in your local `.env`, and review every enabled command in `config/mcp_servers.json` before starting Jarvis. MCP servers execute with the permissions of your Windows user account. The launcher filters inherited environment variables to avoid passing API keys by default, but any variables deliberately added in an MCP server's `env` configuration are available to that server.

**Dynamic Python execution is not a security sandbox.** `JARVIS_ALLOW_CODE_EXECUTION=0` is the default and should remain off unless you have reviewed and approved the code you will execute. Even when enabled, the separate temporary folder, `sys.executable -I`, and filtered environment do **not** restrict access to your files, network, or Windows permissions. Do not let an LLM autonomously execute untrusted code.

Use `run generated python to …` to request a script. When both opt-ins are enabled, the system agent asks before sending instructions to Groq or Gemini, then asks separately before starting the interpreter. Review the entire source in **Show Details**. A direct Python action also requires source approval. Scripts accept up to 20,000 characters of UTF-8 text without encoding declarations or hidden control characters. The runner limits combined stdout and stderr to 64 KiB and stops the interpreter after 30 seconds or on Stop. Earlier effects and descendant processes can remain.

The local n8n notification server remains disabled until `N8N_NOTIFY_TOKEN` is set. When enabled, it authenticates incoming requests, binds to loopback by default, limits payload size, and uses bounded socket reads. For future centralized action approvals and an emergency stop, see [issue #17](https://github.com/krishbindal/jarvis-/issues/17).

### Per-action approvals

The desktop UI asks for explicit **Yes/No confirmation** before sensitive filesystem changes, dynamic skills, MCP calls, code execution, webhook delivery, screen capture, process/power commands, and automation click/type/download steps. Each approval is tied to a single pending action; an LLM cannot authorize itself by putting `"approved": true` in a command's extra fields.

The optional local camera helper requires `JARVIS_ALLOW_LOCAL_CAMERA=1`, OpenCV and a fresh approval for each image. It saves a single JPEG in the resolved `Pictures/JARVIS` folder under your home directory. Check whether your system syncs that folder to cloud storage. The optional Word helper needs Microsoft Word and `docx2pdf`. It checks the file allow-list, requests permission to open the DOCX in Word and refuses existing PDF destinations. These helpers are callable utilities. They do not add new voice commands.

**Maintenance** only offers individual deletion of JARVIS partial downloads older than 24 hours. Use `run system cleanup` to review up to ten matching files in the configured, allowed download folder. The mechanic skips links and directories and stops on refusal. It no longer sweeps system temp folders or accepts process IDs. Use `close <app name>` for a separately confirmed close request.

**Music** requests confirmation before sending the search to YouTube. Check the query, save folder and playback setting under **Show Details**. Downloads use a temporary folder, filtered subprocess environment and the configured size limit. Stop during transfer can take until the downloader returns or times out.

For n8n and MCP, use **Show Details** to inspect the full JSON before approving. The dialog identifies the webhook origin or MCP server and tool. Webhook paths and query strings can contain secrets, so check those in your local configuration. Requests are limited to 16 KiB of compact UTF-8 JSON and 32 nesting levels. Automatic forwarding of the preceding tool result to n8n has been removed. Include the intended data explicitly in the request. A Stop after dispatch cannot recall data or reverse a remote action.

Use `download file from https://example.org/Report.pdf`, `download video <YouTube URL>` or `convert "C:\Photos\Trip and Family.png" to pdf`. A bare download command asks for the address. Explicit addresses and conversion paths preserve case. Check each URL and destination before approving. File redirects require fresh approval and HTTPS downgrades are refused. Public DNS checks cannot prevent all DNS rebinding. The video downloader manages its own secondary connections. Stop prevents publication at the last cancellation check, but an active network read or converter may take time to return.

For `email to Pat@example.org saying Hello and welcome` or `message Pat saying Hello and welcome`, everything after the message delimiter belongs to the body, including command-like phrases. Issue any next command separately. Verify the exact recipient and body with **Show Details**. Email approval submits to SMTP. WhatsApp approval opens a draft and exposes the text and number to the browser and service. You still press Send yourself. Recognized communication commands skip conversation storage and personality learning. Existing records, browser history and provider logs are separate.

File approvals show the resolved source and final destination. If a file changes during approval, review it and issue a fresh command. Stop during a staged copy prevents publication at the final cancellation check. These checks cannot eliminate every race with other programs.

Closing an application by name can affect **all matching instances**. Save your work before approving. Windows receives a normal close request without forced termination or child-process selection. An app can decline or prompt you to save. A timeout leaves the outcome unknown.

If the Qt UI is absent or closes, actions needing approval are **denied** rather than executed. The Stop command also cancels outstanding approval requests. No approval is retained between actions. This is an application-level confirmation layer, **not** a security sandbox or a guarantee that every possible side effect is covered. Hardware and interactive confirmation behavior must be verified on Windows before relying on it.

### Separate privacy consent controls

On Windows, use `Click "Save and Close"`, `Click the Save button` or `Click element btnSave` to request a control by exact name or AutomationId. Keep the target window active, check the control and window in the dialog, then refocus that window within five seconds of choosing Yes. JARVIS requires a unique visible, enabled control that supports Windows Invoke. If Windows returns an uncertain result, check the application before trying again.

For a pointer click, position the mouse over the desired control before the request. The dialog shows the window and screen coordinates. After approval JARVIS moves the pointer back to that point and checks the window and relative position again. A description such as “Save” cannot identify the underlying control. Verify the displayed point before approving.

**Credentials alone do not authorize sharing personal data.** By default, Jarvis uses local Vosk for command recognition even if a Groq key is configured. Enable `JARVIS_ALLOW_CLOUD_STT=1` only to allow sending recorded microphone audio to Groq. Cloud screen analysis and screenshot uploads require `JARVIS_ALLOW_CLOUD_VISION=1`, including on-demand screen descriptions and element recognition. This includes images that may contain passwords, messages or private documents.

With cloud vision enabled and a Gemini key configured, “describe my screen”
requests capture approval and sends a fresh frame from memory. A failed
capture returns an unavailable result. “Take screenshot” requests one approval to save
all monitors at full resolution in a new `assets/memory/jarvis_vision_*.png`
file. This needs a filesystem that supports hard links, such as NTFS.
With `JARVIS_ALLOW_LOCAL_SCREEN_SNAPSHOTS=1`, photographic memory replaces
its rolling `assets/memory/photo_memory.png` after a successful capture.

Windows clipboard polling requires `JARVIS_ENABLE_CLIPBOARD_MONITOR=1` and at least one feature below.

- `JARVIS_ALLOW_CLOUD_CLIPBOARD=1` requests approval for each eligible link, code sample or long text. The dialog previews the excerpt, with up to 1,000 characters available in the details. Responses appear in the dashboard.
- `JARVIS_REMEMBER_CLIPBOARD=1` automatically stores the first 200 characters of eligible items longer than 500 characters as a local SQLite observation. This runs independently of provider approval.

The monitor skips items over 65,536 characters and items matching common credential patterns, including private key headers and bearer tokens. Unrecognized secrets can still pass the filter. Command-text logging defaults off (`JARVIS_LOG_COMMAND_TEXT=0`).

**Limitations:** Other features can still explicitly send text to configured AI providers, and memory/history persist in local SQLite. These settings are controls for the specified automatic flows, not a full data-loss prevention system or a security boundary.

## Evidence-based actions and refreshed dashboard

The dashboard includes a mission-control HUD, a plain-text event timeline, a privacy summary drawn from the actual `.env` controls, explicit execution status, Run/Talk/Stop controls, and suggestions that **only fill** the command field. Its console inserts literal text to avoid treating user or tool output as HTML.

**Execution result contract:** A tool must return a structured dictionary containing `success: true` or `success: false`. Missing/contradictory status is treated as unverified or failure. AI-proposed messages are never used as proof that a file was changed, a browser opened, a message sent, or the task finished. For multi-step and agent flows, Jarvis states how many executor steps reported success and when work stopped. Tool reports are not independent proof of external state.

**Model hallucinations:** No AI can be guaranteed hallucination-free. Unsupported actions, non-existent skills, malformed parameters, self-granted approvals, overlong plans, and model-generated Python without a separate opt-in are rejected. Jarvis only runs one command at a time to avoid shared-state races. Informational AI answers are labeled **not independently verified**.

The Windows GitHub Actions job measures selected-module code coverage and performs a real headless PySide6 widget smoke test, saving `jarvis-dashboard-headless.png` when the offscreen platform supports it. This screenshot does not prove on-screen rendering or real Windows automation on your laptop.

See the [deep audit findings](docs/DEEP_AUDIT.md) and the [release-readiness checklist](docs/RELEASE_READINESS.md) for hardware, API-provider and desktop validation that CI cannot establish.

### Source-backed research and honest launch status

Try `Verify DOI 10.1038/s41467-023-41971-7`, approve the lookup and type `Show source 1`. If an abstract is available, copy a complete sentence after `Check claim `. Change a year and repeat. The dashboard distinguishes a matching sentence from related wording and highlights some number, unit and negation differences. Case and internal punctuation matter. Compare each quote with its linked publication before relying on it. A match cannot establish truth.

`Research solar energy` asks Wikipedia for up to two introductions and two publication indexes for up to three records each. The legacy skill path for general investigations retrieves up to three Wikipedia introductions. The standalone commands keep the last approved results in memory separately for text and voice. A new lookup replaces the list even if denied or unsuccessful. Access expires after 15 minutes. Use `Clear research` to discard the list sooner.

Follow-ups run locally. They quote up to three distinct records and exclude conflicting records and titles from matching. The search can miss paraphrases, abbreviations, unsupported markup and incomplete excerpts. It does not retrieve full papers. Run `python -m scripts.evaluate_research_evidence` for the offline citation checks.

On Windows, `Open Instagram` and `Open Insta app` check registered apps, then exact Start menu and Desktop shortcuts. Review the Windows app ID or shortcut path before approving. A denied, ambiguous or failed launch never switches to the browser. A packaged web app can still use Edge internally. Use `Open Instagram website` for the default browser, `Open Instagram in Chrome` for a standard Chrome installation or `Instagram for @example` for a profile. For registered apps, system utilities and standard browser installations, JARVIS checks for a visible foreground window with the matching Windows app ID or executable path. **APP WINDOW OBSERVED** means two samples matched within 1.5 seconds. A previously open window can match. **APP LAUNCH REQUESTED** means Windows received a request but the window identity remains unconfirmed. This can happen with shortcuts, slow apps and web wrappers. JARVIS stops the remaining steps in that sequence. Check the window before issuing the next command. Neither status verifies the contents of a window or tab. Parsed commands in the LRU cache are now deep-copied on storage and lookup, so downstream execution cannot alter another command's cached target.

### Honest routing-only diagnostic statistics

`python stress_test_driver.py` now writes `artifacts/routing_check.json`, which reports **only command-parser recognition and measured parsing time**. It does not execute system actions or verify task completion. The old checked-in `assets/logs/stress_test_report.json` was removed because it labeled simulated routes as `PASSED`, which could be mistaken for real end-to-end test evidence. For actual automated execution tests, inspect GitHub Actions results and their commit SHAs; for microphone, browser and app-control validation, run the Windows acceptance checklist.

### Current readiness reports (no fabricated "READY" statuses)

Run `python -m diagnostics.final_report` or `python -m diagnostics.jarvis_master_check`. Both generate `artifacts/readiness/readiness-evidence.json` and `artifacts/readiness/READINESS_REPORT.md` with the current timestamp, Git commit when available, platform and **the precise scope of every check**.

These diagnostics never claim "fully operational" or production readiness. A configured cloud API key does **not** establish that a provider responds; a Vosk directory does **not** establish working speech recognition, and a Python import path does not establish working hardware. Local Ollama HTTP probing is optional with `--probe-ollama`. The report reads the **process environment**, not `.env` credentials, and prints neither keys nor private messages. Inspect the report before sharing it; commit and host identifiers may still identify your environment.

The old `diagnostics/reports/setup_report.json` was removed because its machine-specific readiness labels were stale. The legacy `diagnostics/jarvis_performance_suite.py` now exits nonzero and explains where actual headless CI measurements live; it no longer presents outdated synthetic checks as a modern end-to-end benchmark. See `docs/RELEASE_READINESS.md` for hardware acceptance criteria.

### Browser skill limitations and verified outcomes

The browser skill does **not** attach to your existing Chrome/Edge tabs. `scroll this page`, `open first result` and `extract from current page` now return an explicit **unavailable** status instead of opening a fresh blank tab and falsely claiming success. To read content, supply an explicit URL (for example, `read this page https://example.com/article`). Review the destination before navigation. For page reads, Playwright requests one approved document in a temporary browser with scripts, redirects and secondary requests blocked. Supply the final URL. JavaScript-only pages may have no readable content. Run `python -m scripts.evaluate_browser_consent` to check the behavior against a local server.

`go to example.com` requests an operating-system/browser handoff only; it does not prove the page loaded. Google searching reports only the headings actually observed on the result page, URL-encodes the query and does **not** claim that headings verify the underlying links or facts. Playwright Chromium must be installed for content fetching. A full persisted-browser session controller remains an open feature, not a completed capability.

### Music downloads and playback evidence

The `music` skill now waits for `yt-dlp` to complete and checks that a **nonempty MP3** exists before reporting a download. Each destination filename is unique, so an existing file is not overwritten. Download or conversion failure returns an error, not a premature success.

Playback requires `pygame.mixer.music.play()` to return without error **and** the mixer to report active playback. That confirms the mixer state, **not** audible sound from your laptop speakers. `pause music` and `stop music` report the mixer operation actually requested. Downloads need internet, `yt-dlp`, and a compatible ffmpeg installation; playback additionally needs a working audio output device. Background threads no longer announce completion before it can be checked. Source media rights remain the user's responsibility.

### Webhook and conversion outcome safeguards

The n8n automation skill now **fails** when no webhook URL is configured; it no longer simulates success. For a configured endpoint, external URLs require HTTPS (local loopback can use HTTP). Redirects are rejected, request parameters are size-limited, and an HTTP 200/201/202/204 only means the webhook **accepted** the request—not that a downstream workflow or device completed an action. User approval remains required for the automation skill.

FFmpeg MP3 and Pillow PDF conversions use unique final filenames and a temporary directory, never `-y` overwriting previous files. MP3 conversion has a 120-second timeout. A successful result requires an observed nonempty output file; PDF additionally checks the file signature. These checks do **not** prove audio quality or PDF rendering. Conversion actions still require explicit user approval.

System-check command replies now state that they generated a **non-invasive** diagnostic inventory, not that microphones, speakers, cloud providers, or desktop actions have been validated.

### AI explanations without tool execution

A valid AI JSON response may deliberately contain `"steps": []` with a meaningful explanation, such as why a requested action is unavailable. Groq, Gemini and Ollama now accept that **only when the JSON structure is valid**; malformed content is not converted into an apparent no-action response. Jarvis displays the AI explanation under `not_executed`, explicitly saying that no tool ran and the answer has not been independently verified. A model-generated response alone is never evidence that a file was changed, a message was sent, or a website was opened.

### Source-linked quick search

The `quick_search` action now reports success **only when the DuckDuckGo provider actually returns attributable HTTPS search-result URLs**. Each result displays a title, the original URL, and a clearly marked *unverified search snippet*. Missing results, unavailable providers, malformed or local-network links cannot count as successful research. The result's `source_count` is the number of accepted links, **not** the number of fact-checked articles.

This action does **not** visit the referenced pages, independently verify claims, or provide comprehensive research. Such evidence needs a separate browser/source-reading workflow with user permission.

### Concurrent filesystem collisions

`copy_file`, `move_file`, and `rename_file` now publish regular files using an atomic **no-overwrite** hard-link step instead of check-then-copy or check-then-rename. If another process creates the destination during the operation, Jarvis refuses rather than replacing that file. The opt-in file organizer uses the same safeguard and tries a numbered filename for collisions. Staging files are cleaned up after copy attempts.

**Limitations:** The move/rename helper requires filesystem hard-link support and cannot move files across separate volumes. Unsupported operations fail without automatically falling back to overwrite-capable APIs. Moving/renaming directories is not supported by these regular-file actions. If a file is published but source deletion fails, Jarvis reports a partial outcome; inspect both files before retrying. These safeguards are not an operating-system sandbox and do not prevent other applications from modifying files they own.
