# JARVIS feature guide and engineering priorities

Use the new **Start JARVIS.cmd** in the extracted update directory if you already have the Windows test kit. The old shortcut launches the earlier code. For a fresh installation, see the [Windows instructions](../README.md#guided-windows-hardware-test).

## What you can try

| Area | Example or control | What to expect and what to check |
| --- | --- | --- |
| Local arithmetic | `calculate sqrt(81) + 2^3` | Local answer of 17.0. Short real-number expressions and common functions use a bounded evaluator. |
| Files | `open Downloads`, `list files`, `search file report.pdf in Documents` | Opens an existing folder, lists files or searches allowed directories locally. Copy, rename, move and delete operations require approval and respect configured file limits. |
| Conversion | **Convert file** or `file conversions` | Images, plain text to PDF, selectable PDF text to TXT and media to MP3 with FFmpeg. Choose **TXT (selected pages)** to extract a range such as `1,3-5`. Originals are preserved. The dashboard lacks OCR and a general Office converter. |
| Installed apps | `open Instagram`, `open Notepad` | Windows checks for the installed app, system utility or matching shortcut. Inspect the app ID or shortcut when prompted. Look for **APP WINDOW OBSERVED** or **APP LAUNCH REQUESTED**. Check the content yourself. An installed web app may still run inside a browser runtime. |
| Browser selection | `open GitHub in Chrome`, `open https://example.org/Guide in Firefox` | Check the Windows executable and destination in the approval. A failed named launch stops the sequence. A website request without browser selection or context uses the default handler. |
| Keyboard and pointer | `Type "Maple 17"`, `Press Ctrl+S`, `Click the Save button` | Use a disposable document. Confirm the target window and refocus it. Keyboard delivery cannot establish whether the document was saved. Exact Windows control invocation requires a unique accessible control. |
| Voice | **TALK**, **Change mic**, **Retry mic**, **Stop** | Local Vosk recognition and speech playback with optional cloud services. The test kit uses manual activation. Hardware accuracy varies by input device, language and noise. |
| Chat and planning | `Explain recursion` then `Give me an example` | Requires a model. The test kit uses local Ollama. Source installs can use Groq or Gemini. AI answers are labeled as unverified. Task plans have step limits and duplicate checks. |
| Recall and notes | `What did I just ask?`, `Search my notes for maple` | Recent history lives in local SQLite. Explicit note search covers a configured folder of TXT and Markdown files. Semantic matching needs a local embedding model. Filtering can miss secrets. |
| Research | `Summarize this page https://example.org` | Page reading needs browser dependencies and consent. Encyclopedia lookup can return linked excerpts. Retrieved text and headings alone cannot verify each claim. |
| Communication | `message Pat saying Test draft` | Requires a resolvable contact and approval. WhatsApp opens a draft. SMTP requires configuration. Acceptance by a server does not establish inbox delivery. |
| Reminders | `remind me in 5 minutes to check the build` | Runs while the app stays open. Closing cancels these timers. The stored-job backend has no dashboard editor for recurring jobs. |
| Optional integrations | n8n workflows, MCP tools, screen analysis, clipboard, camera | Each requires its own setup or opt-in. Review the actual destination and payload. The Windows kit intentionally clears many credentials and sharing flags. |
| Optional background help | Proactive notifications and routine suggestions | Disabled by default. Screen-based proposals can appear as suggestions only. The app-change observer no longer stores raw commands or window titles, or counts an unchanged desktop repeatedly. Existing databases remain unchanged. |

## Check a microphone on Windows

Close the dashboard. Run **Test microphone.cmd** from the extracted update folder. Start with **8** and select an input number. Windows can list the same hardware under several drivers. Try the Windows WASAPI entry. Type **yes** when prompted, then speak at the cue. If the level check succeeds, try **2** on the same input for six prompted phrases. A format check alone cannot establish that the microphone receives sound.

| Result | Next step |
| --- | --- |
| `signal_silent` or `signal_low` | Check mute, input selection and Windows input volume. |
| `signal_clipping` | Lower the input volume or move the microphone farther away. |
| `signal_incomplete` | Check the driver or try another entry. Frame totals outside 95–105% of the expected count, drops or overflows invalidate the reading. |
| `signal_detected` | Some audio arrived. Background sound can also trigger this result. Run the prompted test. |
| `declined` or `interrupted` | The test stopped before completion. No accuracy score is available. |

The [microphone validation report](evaluations/microphone-fd2d4a7.json) uses synthetic input on Linux. The short level check flags digital silence, an RMS level below roughly −50 dBFS, and at least 1% of samples at full scale. These thresholds are troubleshooting aids. Reports contain counts and levels. No captured audio, device names or transcripts are saved by the microphone tests. The full assistant has separate conversation history and sharing settings.

## What changed after the OpenJarvis comparison

- The [Windows foreground check](../executor/launch_evidence.py) compares the process app ID or executable path in two consecutive samples. A title alone cannot confirm identity. Shortcuts and unconfirmed requests stop the rest of the sequence. Test with `python -m unittest tests.test_launch_evidence tests.test_windows_app_catalog tests.test_windows_launch`.
- The [PDF worker](../executor/pdf_text_worker.py) checks selected pages against the actual document size before writing. Try `Extract pages 1,3-5 from "report.pdf" to TXT`. The permission dialog includes the selection. Run `python -m unittest tests.test_pdf_pages` for the extraction, malformed range, approval and picker checks.

- Reproduced local file searches reaching web search and normalization changing the path in a deletion proposal. Explicit file commands now bypass AI planning and web search. Names retain casing, spaces and words like Jarvis. [Local search](../executor/system_executor.py) stops at configured limits and labels partial results.

- Reproduced named browser failure sending a URL to the default browser. The [launch handler](../core/action_registry.py) now stops. Windows uses [known executable locations](../executor/browser_apps.py) with approval and an identity check before launch.
- Reproduced website and folder instructions reaching the app-name lookup. The [shared parser](../core/command_parser.py) recognizes website shortcuts and [the dashboard worker](../core/app.py) keeps folder commands on the folder route.
- Reproduced scheduled command denial triggering another handler and a launch receipt being recorded as completed. The [scheduler](../brain/autonomy_engine.py) now avoids that retry and checks the foreground process before recording one-off app completion. A process match still cannot prove a specific document or tab opened.
- Reduced unsolicited context in the two AI planners. Free-form window titles are excluded from those prompts. Screen-derived suggestions cannot dispatch through the [proactive engine](../brain/proactive_engine.py). Explicit screen sharing and existing transcripts have separate controls.

See the [OpenJarvis source comparison](OPENJARVIS_COMPARISON.md) for component provenance and the [earlier desktop review](evaluations/desktop-review-f65c536.json). The [launch and PDF validation](evaluations/launch-pdf-904bd0c.json) records 649 passing tests, 10 offscreen startup and shutdown cycles, and two simulated Windows launch outcomes on Linux. Run `python -m unittest tests.test_browser_choice tests.test_private_file_routing tests.test_autonomy_dispatch_evidence tests.test_observation_boundaries` for the focused checks.

## What to improve next

| Priority | Proposed change | Evidence required before release |
| --- | --- | --- |
| 1 | Validate foreground matching on physical Windows hardware. Add an installed-app and browser picker for duplicate names and custom locations. | On a physical Windows PC, try Instagram installed, missing, denied, already open and slow to appear. Confirm that no unintended browser or second window opens. Preserve an unverified status when identity is ambiguous. |
| 2 | Show the selected microphone, installed Ollama model and missing dependencies in one setup screen. Offer a measured warm-up and a clear recovery action. | On a cold boot, exercise absent models, wrong tags, disconnected audio, sleep and resume. Record median and p95 response time, recognition errors in quiet and noise, and audio drops over 30 minutes. |
| 3 | Use one tool specification for routing, model instructions, permissions and results. Isolate generated code before expanding autonomous actions. | Test denial, timeout, focus change, replay and cancellation for every sensitive handler. Verify filesystem and network isolation. Keep model-generated execution disabled until then. |
| 4 | Add review, export, deletion and retention settings for memory. Separate scheduled jobs from session timers in the UI. | Confirm deletion across transcripts, observations and embeddings. Restart during a reminder and verify one delivery without repeating side effects. |
| 5 | Add OCR and Office conversion as optional workers, with format checks and document previews. | Test scanned, encrypted, malformed and large inputs. Verify output readability, collision handling and cancellation with originals unchanged. |
| 6 | Expand source verification and use unseen, end-to-end tasks to measure model quality. | Score correct outcomes, unsupported claims, missed clarifications, wrong actions, recovery, latency and cost. Use authorized test accounts to check real delivery and read-back. |

The current results support specific local behaviors. A production rating still needs physical device tests, longer sessions and verified live outcomes. See the [release checklist](RELEASE_READINESS.md).
