# JARVIS-X release evidence checklist

[Local acceptance results through f86a597](ACCEPTANCE-f86a597.md) include speech replay, desktop lifecycle, local model requests and service checks.

## What counts as verified

- **CI compilation and unit tests:** Read the latest GitHub Actions run for the exact commit. Report the actual `Ran N tests`, failures and skips from job logs.
- **Dependency consistency:** The Windows workflow installs the 23 direct packages constrained by `constraints-win311.txt` (versions observed in a successful real Windows CI run) and runs `pip check`. This is **not** a complete transitive lockfile. The workflow uploads the complete `pip freeze --all` output for the actual tested machine.
- **Headless UI:** CI constructs the PySide6 main window/overlay under the offscreen Qt platform and uploads timing plus process RSS measurements to `artifacts/headless_qt_benchmark.json`. These are measurements **of the GitHub runner**, not of a user laptop or real desktop.
- **MCP:** The separate workflow runs a real local echo MCP server roundtrip on Windows and Ubuntu. Other MCP providers are not tested in this workflow.

## Manual Windows acceptance test (complete with real measured results)

Keep original logs and the exact git commit SHA. No estimated or generated pass counts.

- [ ] Clean Windows 10/11 64-bit with Python 3.11. Capture OS build, CPU, memory and Python version
- [ ] `python -m pip install -r requirements.txt -c constraints-win311.txt` completes and `python -m pip check` passes
- [ ] `python main.py --doctor` reports the installed assets / provider readiness
- [ ] Run 10 actual launch/close cycles; collect average, p50/p95 latency, runtime process count and leftover microphone/port locks
- [ ] Type a command, receive a result, and close the Qt main window without orphan assistant processes
- [ ] Provision and verify an English Vosk model; test TALK input and repeat after idle/sleep
- [ ] Provision OpenWakeWord models; test actual activation precision and false-trigger behavior
- [ ] Test speaker TTS with the intended laptop audio output and interruption
- [ ] With real credentials and explicit opt-ins, test Groq, Gemini and Ollama independently; record response/error details without including secrets
- [ ] Test read-only desktop actions followed by user-confirmed filesystem/communication actions
- [ ] Test approval denial, timeout, cancel and UI shutdown under concurrent requests
- [ ] Test clipboard, vision and cloud STT opt-ins with private-data canaries; confirm nothing is uploaded with opt-ins off
- [ ] Test application on multiple monitor DPI layouts and during network loss
- [ ] Perform a 30-minute voice/audio soak, capturing observed queue drops and system memory from the actual device
- [ ] Verify no API keys, email passwords, screenshots or private transcripts appear in published artifacts and CI logs

## Release threshold

Do **not** call the project 9/10, production-ready, reliable in every environment, or fully functional merely because CI is green. Require the hardware checklist, review of remaining P1 security/privacy issues, and a measured acceptance report. Any unchecked item stays explicitly **not verified**.

## Version provenance

The direct dependency pins were extracted from the `Successfully installed` record of the successful Windows CI run [44939263779](https://github.com/krishbindal/jarvis-/actions/runs/44939263779) at commit `3aef16dfe1a45f1aa0771cfc93405801653435b7`. The new workflow re-tests the pinned environment and captures the full resolved list in a build artifact.

## Reproduce the offline checks

From the repository root in the configured Python environment, run
`python -m unittest discover -s tests -v` and check the process exit code
as well as the unittest summary. Then run
`python scripts/ci_headless_benchmark.py` for Qt startup timing and RSS.
The planner regression cases in `tests/test_planner_context_evidence.py`
exercise empty permissions, step budgets, duplicate tool requests, malformed
arguments and failed follow-up actions using fixed inputs. They require no
provider credentials. Live model planning quality needs separate measurement.

To verify MCP locally, install `requirements-mcp.txt` and run
`python verify_mcp.py`. This starts a temporary local echo server, checks
discovery and the returned text, and verifies shutdown. The command exits
with a failure status if the SDK is missing or a check fails.

### Agent planning evaluation

Run `python -m scripts.evaluate_agent_planner` from the repository root.
It sends six fixed prompts with synthetic context through the normal Groq and
Ollama planner path. It records the proposed first action, narration, elapsed
time and pass count as JSON. No proposed action executes. The clarification
case checks for an empty plan and a question. The typing case compares exact
text. A missing provider yields failed cases. Record the commit, configured
providers and models with each run. This narrow evaluation covers first-step
selection; task completion requires separate execution evidence.

On 3 December 2026, the six-case planner evaluation ran against two local
models on a Linux CPU with a two-core quota and 8 GiB memory limit. With the
schema-constrained planner, Qwen 2.5 1.5B passed 5/6 cases at the default
8-second timeout. Llama 3 timed out on all six at 8 seconds and passed 5/6
with a 45-second timeout. Both models proposed a tool for the ambiguous
request. The prompts were used during development. Independent prompts and
end-to-end task completion remain release tests.
[Per-case proposals, timings and model digests](evaluations/local-planner-2026-12-03.json)

### Offline speech fixture

With Vosk installed, set `VOICE_MODEL_PATH` to the extracted
`vosk-model-small-en-us-0.15` directory and `JARVIS_ALLOW_CLOUD_STT=0`.
Run the following from the repository root with an FFmpeg build that includes
the Flite speech synthesizer. The silence at the end lets Vosk detect the end
of the utterance.

```sh
ffmpeg -v error -f lavfi -i 'flite=text=open the calculator:voice=slt' -af apad=pad_dur=1.5 -ar 16000 -ac 1 command.wav
python -m scripts.evaluate_voice_wav command.wav "open the calculator"
```

On Linux with Python 3.12.14, the voice listener delivered the exact expected
command through the application event bus. One run processed the synthetic
fixture in 526.61 ms after model initialization. The WAV SHA-256 was
`4ff35946ab7ceac8113be88e6e99b65c2fe0ff0de64c1e1a8974a16f9088bfba`.
This exercises offline transcription and command delivery. Wake-word accuracy,
microphone input, speaker output and acoustic echo require hardware trials.
[Vosk model downloads](https://alphacephei.com/vosk/models)

### Offscreen approval acceptance

`python -m unittest discover -s tests -p test_approval_dialog.py -v` drives
the real Qt dialog from a worker request. On Linux, choosing No kept a
temporary file, and choosing Yes removed it through the action registry.
An expired request dismissed its dialog, and closing the window denied a
pending request. The test uses programmatic button clicks with Qt's offscreen
platform. Windows focus behavior and physical input remain hardware checks.

### Multi-turn clarification

The command worker was evaluated on 18 project-authored dialogues. Fourteen
first turns lacked an application, URL or literal text. The other four were
controls with sufficient information to act. A dialogue passed when the worker
asked before dispatch on an ambiguous turn and sent exactly the expected action
and target on each concrete turn. Executors recorded calls and returned failure
so the benchmark could measure decisions without changing the desktop.

| Fixture group | Premature dispatches before → after | Dialogues passed before → after |
| --- | --- | --- |
| Development | 3/3 → 0/3 | 1/4 → 4/4 |
| Held out for the initial fix | 4/4 → 0/4 | 2/6 → 6/6 |
| Additional free-form requests | 3/3 → 0/3 | 0/3 → 3/3 |
| Validation committed before the expanded fix | 4/4 → 0/4 | 1/5 → 5/5 |

The initial fix still dispatched prematurely on all three additional free-form
requests. The expanded fix asks for the missing target or text and can bind a
reply from the same input channel for up to 120 seconds. Quoted typing replies
preserve case and punctuation and pass through keyboard approval. These results
cover a single run per fixture and include overlapping phrasings. Generalization
to independently collected requests and actual Windows outcomes require
separate measurements.
[Per-turn inputs, dispatches, messages, revisions and model digest](evaluations/multiturn-clarification-2026-12-04.json)

To reproduce, start Ollama on localhost port 11434 and install the local model
with `ollama pull qwen2.5:1.5b`. From the repository root in the project
environment, run the following in a POSIX shell. The harness exits with a
failure status if any dialogue in that group misses its expected behavior.
Routes handled directly by the command worker can complete without inference.

```sh
export MODEL_NAME=qwen2.5:1.5b GEMINI_API_KEY='' GROQ_API_KEY=''
for group in development heldout freeform validation; do
  python -m scripts.evaluate_clarification "$group" "$group.json" || exit 1
done
```

### Offline spoken reply and approval

On 4 December 2026, the Linux fixture played “close that program” and
“calculator” through Vosk on separate TALK activations. At commit `70a4d5e`
the worker asked which program to close, then timed out waiting for the second
transcript at the command event. With the voice reply fix, the Qt dialog
displayed `kill_process` and target `calc`. A programmatic click on **No**
produced `approval_required`. The test recorded zero calls to the replacement
process-termination handler. This exercises recognition, routing and denial
with synthetic audio and offscreen widgets. Microphone capture, acoustic echo
and physical input on Windows remain acceptance tests.

To reproduce in a POSIX shell, set `VOICE_MODEL_PATH` to the extracted
`vosk-model-small-en-us-0.15` directory and use FFmpeg with the Flite filter.

```sh
export JARVIS_VOICE_FIXTURE_DIR="$(mktemp -d)"
ffmpeg -v error -f lavfi -i 'flite=text=close that program:voice=slt' -af apad=pad_dur=1.5 -ac 1 -ar 16000 "$JARVIS_VOICE_FIXTURE_DIR/close.wav"
ffmpeg -v error -f lavfi -i 'flite=text=calculator:voice=slt' -af apad=pad_dur=1.5 -ac 1 -ar 16000 "$JARVIS_VOICE_FIXTURE_DIR/calculator.wav"
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -p test_approval_dialog.py -k offline_spoken -v
```

### Stop during planning or between actions

The command-concurrency tests hold the automation planner at a synchronization
point, submit Stop through the command entry point, then release the planner.
On the baseline at `a8854f4` the recording executor received one app launch
after Stop. With cooperative cancellation the executor received zero calls
and the worker returned `cancelled`. A two-step plan interrupted during its
first action retained that action's successful result and skipped the second.
The offscreen Qt Stop button test also checks that a cancelled worker cannot
open a second approval dialog.

Run `python -m unittest discover -s tests -p test_command_concurrency.py -v`
and `python -m unittest discover -s tests -p test_approval_dialog.py -k stop_button -v`.
The fixtures use a controlled planner and recording tools. Stop is cooperative
at foreground dispatch boundaries. An external tool already started may finish. The provider-wait measurement below covers the separate inference path.

### Foreground recovery during a delayed model request

Run `python -m scripts.evaluate_stop_latency --trials 5 --delay 0.5`.
A local HTTP server holds an Ollama-compatible model response for half a second.
After the server receives the request, the harness submits Stop. As soon as
the foreground worker releases its slot, the harness submits “open that one”
and waits for the next clarification to finish. Tool executors, speech and
memory writes are replaced for this measurement.

| Linux, five trials per revision | Baseline | Updated |
| --- | ---: | ---: |
| Median Stop to worker release | 501.74 ms | 23.80 ms |
| Median Stop to next command finished | 502.35 ms | 24.99 ms |
| Next command finished before the HTTP response | 0/5 | 5/5 |
| Tool dispatches | 0 | 0 |

A stopped provider request may continue at the service. Up to two foreground
inference requests can remain in transport. When both slots are occupied,
another request for inference waits for capacity and can itself be stopped.
Deterministic commands can run during that wait once the foreground command
has been stopped. Desktop actions retain their normal execution and approval
boundaries. These timings cover the Linux fixture with synthetic model output.
[Individual trial results](evaluations/stop-latency-2026-12-05.json)

### Current screen evidence

At `c4bd56b`, a forced capture failure and a previously saved synthetic PNG
caused the on-demand description path to submit the old pixels to a recording
provider. The updated regression exercises both recent and old file timestamps.
In each case the capture failure returns unavailable with zero provider calls.
A successful synthetic capture travels through the command worker after approval
and reaches the recording provider with the expected pixels. The description
path leaves its temporary working directory empty.

Run `python -m unittest discover -s tests -p test_screen_observations.py -v`.
These fixtures also cover denial, missing credentials, expired background
summaries, local-only photographic memory and out-of-monitor element coordinates.
They use synthetic pixels and provider replies. Visual interpretation accuracy
and capture across physical Windows displays require separate testing.

### Background observer shutdown and restart

On the Linux fixture at `3a8525d`, a stopped background worker resumed capturing after a restart. A separate test with identical clock readings allowed an older response to replace the new screen summary. The observer now signals each session independently and invalidates each abandoned capture. A restart requested during a blocked call reuses the worker after that call returns. A request already sent can still finish.

Run `python -m unittest discover -s tests -p test_vision_lifecycle.py -v`. The six cases exercise restart, capture cancellation before upload, obsolete responses, repeated timestamps, interruptible failure backoff and shutdown subscriptions. Ten consecutive runs passed all 60 case executions using synthetic observations.

### Local recall after restart

At `a10e53e`, the router returned `unknown` for “What was my last command?”, “What did I just ask?”, “What was your last reply?” and “What happened to my last command?”. The foreground worker now handles standalone recall directly from SQLite. Run `python -m unittest discover -s tests -p test_conversation_recall.py -v` to exercise recall, interrupted reads, denied actions, write rollback, legacy records, display and error handling.

The speech benchmark writes a synthetic denied request into a temporary database, exits the writer, then starts a fresh process for offline recognition and recall. On Linux with Python 3.12.14 and `vosk-model-small-en-us-0.15`, all three synthesized questions returned the expected stored evidence. One run took 472, 556 and 602 ms respectively, from WAV processing through the command result after model initialization. Each case starts its own listener. Speech output is stubbed. Physical audio and wake-word activation require separate trials. [Per-question results and WAV hashes](evaluations/voice-recall-2026-12-05.json)

To reproduce with FFmpeg/Flite, set `VOICE_MODEL_PATH` to the installed model directory and run from the repository root in a POSIX shell.

```sh
wav_dir=$(mktemp -d)
for phrase in 'what did i just ask' 'what was your last reply' 'what happened to my last command'; do
    ffmpeg -v error -f lavfi -i "flite=text=$phrase:voice=slt" -af apad=pad_dur=1.5 -ar 16000 -ac 1 "$wav_dir/$phrase.wav" || exit 1
done
python -m scripts.evaluate_conversation_recall "$wav_dir"
```

### Identifying headless Qt measurements

Run `python scripts/ci_headless_benchmark.py` locally or in GitHub Actions. The JSON records the observed Qt platform, OS, Python version, GitHub Actions environment flag, checkout commit and working-tree status. An exported source directory has a null commit and working-tree status. Failed widget checks produce a nonzero exit even with Python optimization enabled.

### Coverage process exit and UI shutdown

From the repository root with coverage.py installed, run `python -m scripts.coverage_tests`. Use `--pattern test_eventbus_qt_lifecycle.py` for the window and event-bus cases. Each run creates a directory under `artifacts/` with the child process log and `process.json`, including the checkout, test pattern, Python version and raw exit code. The log enables Python's fault handler and marks when the interpreter reaches the registered exit hook. An exit marker alone cannot confirm successful process teardown. The parent reports failure when the child exits abnormally, even if unittest already printed OK.

Run `python -m scripts.coverage_tests --group split` to isolate Qt, voice, background services and the remaining core modules in separate processes. Use `--group qt`, `--group voice`, `--group services` or `--group core` to repeat a subset. Each subset keeps its own coverage data in the run directory. A failed full Windows run automatically collects these diagnostics and retains the original failure.

For shutdown failures compare `unittest.json` (suite completion), `shutdown.json` (threads at the exit hook) and `process.json` (parent-observed exit). Missing suite evidence fails the run even when the child exits zero. A controlled Linux fixture confirmed that an exit of 1 after a passing suite remains a failure, with the successful suite record preserved. The Windows root cause is still under investigation.

On the Linux offscreen platform at `1b2cdbf`, closing the dashboard left a subscribed toggle callback that could reopen it. The regression now posts events from a worker, closes the dashboard and overlay, then drains queued Qt events and checks the timers and subscriptions. Five consecutive focused runs completed with zero process exit codes. The intermittent Windows coverage exit remains open in [issue #42](https://github.com/krishbindal/jarvis-/issues/42).

### Interrupting speech from the dashboard

At `278c0f5`, the UI's Stop event passed a payload the speech handler could not accept. In a controlled delayed-synthesis run, the utterance played after Stop. Six offline regression cases now exercise cancellation during synthesis, late results, bounded queuing, shutdown, unavailable audio and deferred acknowledgments. Run `python -m unittest discover -s tests -p test_speech_lifecycle.py -v`.

Run `python -m scripts.evaluate_speech_stop` in a separate process to test the offscreen Qt Stop button against pygame's SDL dummy device. Five Linux trials on 6 December 2026 started a five-second synthetic clip, queued another, clicked Stop and observed the mixer idle after the click. Every trial then played a fresh utterance, and synthesis received zero queued pre-Stop messages. The median click-to-channel-check interval was 0.292 ms, with a range of 0.254–0.521 ms. The measured interval covers Qt and the virtual mixer. Acoustic output, device buffering and live synthesis require separate trials.

### Offline speech output and cloud consent

At `999db8c`, disabling cloud speech recognition still allowed the speech output client to receive a synthetic private reply. The regression replaces the Edge client with a recorder and checks that local synthesis failure and permission to upload microphone audio both leave that client untouched when cloud speech output is off. Other cases exercise explicit opt-in, an empty cloud response, failure, cancellation and termination of a local child process.

Run `python -m scripts.evaluate_local_speech PATH_TO_VOSK_MODEL` to generate three English utterances with the host's offline synthesizer and transcribe the resulting WAV files with Vosk. On Linux with FFmpeg/Flite and `vosk-model-small-en-us-0.15`, the transcripts matched all three expected phrases. Synthesis took 103–128 ms per utterance. The playback diagnostic also completed through the SDL dummy device. This measures generated audio and virtual mixer state. The native Windows voice and physical output still require a device trial. [Recorded phrases, audio frames and timings](evaluations/local-speech-2026-12-06.json)

### Proactive session shutdown

At `1905412`, a recording provider returned a synthetic action after the proactive service's stop method had returned. The event bus received the command. A default application shutdown also attempted to stop a proactive engine that had never started.

Run `python -m unittest discover -s tests -p test_proactive_lifecycle.py -v` to check session ownership, restart during a delayed response, cancellation during a notification, and suggestion-only mode. The test bus records proposed commands without executing them. A provider already handling a request can finish after Stop. The stopped session discards its result.

### Missing action targets across planning paths

At `85bbad4`, the foreground command worker offered its recording executor an app literally named “the one i meant. ask me which one if the context is empty.” The standalone agent planner proposed Google Chrome for the same prompt. The router and both planners now share the target check. The foreground regression receives the clarification, supplies a mixed-case URL, and records the executor's denial.

Run `python -m unittest discover -s tests -p test_target_reference.py -v` for the offline cases. The six-case planner benchmark ran once before and once after the change on the same Linux host with Qwen 2.5 1.5B, Groq disabled, and a 20-second local planner timeout. It passed five cases before and six after. The revised planner asked for the target without calling the model. These are development prompts and measure first-step selection. [Per-case results and model digest](evaluations/grounded-targets-2026-12-06.json)

### Explanatory follow-ups

At `6815a42`, “What did you mean by that?” reached the desktop agent loop and “Give me an example” reached both automation and the agent loop. A recorded explanation now supplies one bounded question/answer pair to the conversational model when the user explicitly asks for a follow-up. The immediately preceding human turn must be a linked AI explanation on the same input channel. Tool output, unattributed history and indexed documents are excluded. With no eligible answer, JARVIS asks for the topic. A short voice reply can answer that question.

Run `python -m unittest discover -s tests -p test_explanation_followups.py -v` for checks of routing, SQLite continuity, prompt contents, private data exclusion and missing history. Answer text keeps its unverified status.

In a Linux Qwen 2.5 1.5B trial, a new command worker reopened SQLite and answered “Give me an example” after a fictional glossary explanation. Its answer retained both “Luma-47” and “blue notebook”. It largely repeated the definition. The recording desktop, automation and tool entry points received zero calls.


### Quoted keyboard commands and case-sensitive links

At `2c255cb`, the automation fallback planned a Notepad launch for `Type "Maple  17 and then open Notepad"`. A URL containing the words “Jarvis” and “Please” also lost characters during normalization. The command worker now keeps quoted text together, checks typing approval, and preserves explicit HTTP and HTTPS URLs. Regression tests record which actions reach the keyboard and browser boundaries. They also check that denying the first action stops the sequence.

Run `python -m unittest discover -s tests -p test_literal_operands.py -v` for routing and approval checks. On Linux with Tk, Xvfb, xauth and PyAutoGUI installed, run `python -m scripts.evaluate_keyboard_input` to send keystrokes to a private X11 text widget and compare its contents. Before the X11 change, the widget received `>` for `<`. After the change all five cases passed, including all 95 printable ASCII characters on the default Xvfb keyboard map. The Unicode case left the widget empty and returned an unsupported-text status. Physical Windows keyboard layouts and focus changes during typing still need acceptance testing. [Recorded widget contents](evaluations/x11-keyboard-2026-12-07.json)


### Questions that mention desktop actions

At `07f6210`, the worker sent only “compare http” to chat for “Compare HTTP and HTTPS”. A recording executor also received a media-stop request for “Why do people say 'stop and open Notepad'?” The worker regression now checks the complete provider prompt and verifies zero desktop, automation and agent calls for explanatory topics. Additional tests cover explicit screen and source requests and preservation of a complete search topic in an active browser context. Run `python -m unittest discover -s tests -p test_explanation_followups.py -v` and `python -m unittest discover -s tests -p test_unknown_command_safety.py -v` to reproduce the checks.

### Conversational provider recovery

At `11d4de8`, a blank reply from the first provider ended the request even when the next provider had a usable answer. A valid explanation quoting “AI is currently unavailable” also appeared as an outage. The text-query path now checks the reply and available completion metadata. Empty or truncated replies advance through the configured providers. Explicit withholding metadata ends the request. A model can quote a status message without changing the application status.

Run `python -m unittest discover -s tests -p test_chat_provider_responses.py -v` for the provider and UI status cases. Cloud responses in these tests are fixtures. On 7 December 2026, local Qwen 2.5 1.5B served a conversational test request and passed all six first-step development prompts at a 20-second timeout. The evaluation did not execute the proposed actions. [Recorded model proposals and timings](evaluations/qwen-first-step-2026-12-07.json)

### Advice and foreground process questions

At `d9c2242`, “What happens if I restart?” selected the power handler and “When should I mute the speakers?” selected media control. Worker regressions now distinguish questions about an action from requests to perform it. An explicit foreground application question reads the current process and title from one Win32 window handle. Missing observations produce an unavailable status. The answer names the observed process when available. Window titles are excluded from the spoken status message.

The six development prompts passed again with Qwen 2.5 1.5B configured. The foreground inspection and missing-target prompts used deterministic routing. A Win32 fixture checks handle consistency. Identifying the foreground process on a physical Windows desktop remains an acceptance check. [First-step proposals and timings](evaluations/foreground-planner-2026-12-07.json)

### Stop during keyboard input

On Linux at `e34366b`, stopping a 108-character request after the first character appeared in a private X11 widget still delivered all 108 characters and reported success. After the keyboard loop began checking the command token between characters, the same experiment delivered one character and returned `cancelled`. The dispatch count reports completed keyboard calls. A key or chord already in progress can still finish. Run `python -m scripts.evaluate_keyboard_input` to repeat this experiment and the five input checks. [Recorded widget results](evaluations/x11-keyboard-2026-12-11.json)

### File-operation approval details

The local confirmation now shows source and destination for copy and move, the existing file and proposed name for rename, and the parent directory and folder name for creation. Long paths have an abbreviated preview and an expandable, quoted representation of the complete arguments. The executor retains the arguments shown when it starts waiting for a decision.

Run `python -m unittest discover -s tests -p test_approval_dialog.py -v` with `QT_QPA_PLATFORM=offscreen` for the Qt tests. They use temporary files and real Yes/No buttons to check denial, approval, a changed input dictionary while a dialog is open, and the resulting filesystem contents. The tests do not exercise native Windows focus or screen readers.

### Typing destination and approval

At `4decec5`, changing focus after the first character in a 108-character X11 input sent the remaining 107 characters to the second window. The tool reported success. The typing entry point now captures a native destination before requesting approval, waits for the selected window to regain focus and checks its identity between character dispatches. A timeout or change reports the completed dispatch count. The comparison and OS keyboard event are separate operations. A focus change between them can affect an in-flight event, and two fields inside one native window can share an identity.

Run `python -m scripts.evaluate_keyboard_input` for the seven X11 widget cases (simulated consent), and `python -m scripts.evaluate_keyboard_confirmation` for the real Qt dialog with two target windows in a separate process. Both use private Xvfb displays. The Qt cases cover No, switching to an unrelated window after a request, returning to the approved window and selecting a destination from the JARVIS dashboard. On this Linux run all four passed. Win32 identity checks use fixtures. Physical Windows focus transitions, field selection and elevation boundaries remain acceptance checks. [Recorded baseline and widget results](evaluations/typing-focus-2026-12-11.json)

### Keyboard shortcut dispatch

On Linux at `d85a9b9`, both `not-a-key` and `x++not-a-key` reported success. The second request inserted a stray `x` in the test field. The shortcut tool now validates each name, checks focus before each key-down and attempts key releases in reverse order. A release failure produces `release_unverified`. In a private X11 widget, the malformed chords inserted zero characters, End moved the caret and Shift+Home selected the expected text. The real Qt dialog also confined an approved Backspace to the selected window.

Run `python -m scripts.evaluate_keyboard_input` and `python -m scripts.evaluate_keyboard_confirmation` with Xvfb, xauth, Tk and Qt's XCB support installed. Twelve widget cases and six confirmation cases passed, including rejection of a named F24 key with no X11 keycode on this layout. Windows keyboard layouts, elevated windows and physical focus transitions remain hardware checks. [Observed results](evaluations/keyboard-shortcuts-2026-12-11.json)

### Explicit shortcut routing

At `8078a27`, “Press Ctrl+A” and “Press End” entered the unknown-command route. These forms now reach the keyboard tool through the command worker with no model call. The direct planners also recognize a supplied chord. Worker regressions verify one approval, preservation of key case and termination of a compound request on denial.

The six development prompts passed with Qwen 2.5 1.5B configured. Foreground inspection, the explicit shortcut and missing-target clarification used deterministic rules. The shortcut proposal took 0.37 ms in this run. This measures first-step selection. The separate widget and approval evaluations cover execution. [Recorded planner results](evaluations/explicit-shortcuts-2026-12-11.json)

### Complete automation plans

The planner used to discard an unsupported step and could report a shorter task as successful. It now validates a provider's entire automation proposal before dispatch. If the next provider also supplies an invalid proposal, the command worker reports the rejection. A planner question pauses the whole proposal. Proposed HTTP(S) destinations for navigation or download must match a supplied address or the known URL of a page the user explicitly refers to.

On four fixed development prompts, Qwen 2.5 1.5B with text responses passed 0/4, then 3/4 with an Ollama schema and revised instructions. The third case required opening Notepad and searching the requested phrase in order. In the fourth, the model invented a website for an unspecified destination. After address validation the planner asked for the URL, bringing the run to 4/4. Each stage ran once. These prompts informed development. Wider task coverage, unseen prompts and execution on physical Windows remain unevaluated by this benchmark. [Prompts, proposals and timings](evaluations/automation-complete-plans-2026-12-11.json)

### Pointer approval

Run `python -m scripts.evaluate_pointer_input` with Xvfb, xauth, Tk and PyAutoGUI installed. The fixture moves the cursor during simulated approval and records real mouse events in two windows. At `fb1e479`, two clicks landed on the other window and a third reported success with no event in either window. Denial passed. With window and point verification all four cases passed. Separate offscreen Qt tests drive the real approval buttons with a recording mouse backend. [Observed results](evaluations/pointer-approval-2026-12-12.json)

The check identifies a native window and its relative point. Content can change inside a window or between the final check and OS dispatch. Windows hit testing has fixture coverage and needs a native desktop trial.

### Windows control invocation

At `92476d2` the Windows handler called `NameCondition` and `AutomationIdCondition`, which are absent from the pinned uiautomation 2.0.29 package. Its `GetFirstChildControl` method takes no condition argument. The handler now enumerates native children and siblings, checks the Invoke pattern and compares the selected element before and after approval. Searches stop when they exceed 256 controls. The separate tree reader requests its own consent, checks up to 80 nodes and skips password subtrees.

Run `python -m unittest tests.test_windows_ui tests.test_approval_dialog -v` with `QT_QPA_PLATFORM=offscreen`. The controls use a recording fixture. The Qt test exercises the actual No and Yes buttons. Native acceptance requires a Windows session with a disposable app and a control that increments a visible counter. Check that denial, duplicate labels, replacement of the approved control and switching windows leave the count unchanged. Verify exactly one increment after approving an unchanged target. An accepted Invoke means Windows accepted the request. The application's resulting state needs separate evidence.

### Compound command fallback

At `3a8230a`, an unknown clause followed by an explicit shortcut could reach an additional command interpreter. When a synthetic provider both asked which website to use and proposed an invented address, the recording executor received the URL. The interpreter now pauses on questions and validates every proposed web destination for the clause before its first action. A mismatched address stops the remaining sequence. Earlier completed clauses can still have side effects.

Run `python -m unittest tests.test_compound_plan_safety -v` for the command-worker and provider fixtures. They cover case-sensitive URL operands, browser-skill navigation, downloads, duplicate fields, changed context, ambiguous proposals, incomplete responses and provider refusals. These fixtures use recording executors and synthetic responses.

### Voice controls and stale transcripts

With FFmpeg (including Flite), Vosk and an extracted English model, run
`python -m scripts.evaluate_voice_controls` from the project root with
`VOICE_MODEL_PATH` pointing to the model directory. The evaluator generates
16 kHz mono WAVs and checks command delivery, speech interruptions and
completion counts on an isolated event bus. It exits nonzero on a mismatch.
It skips wake cooldown and never executes desktop commands. The set includes
six control phrases and seven other phrases, including “can sell”, “about”,
“council” and “stop music”. Report the model version alongside the results.

Run `python -m unittest tests.test_voice_cancellation` for deterministic
checks with simulated recognizer results and a blocked provider. A late
transcript must be discarded after a new activation, Stop or shutdown.
These checks do not measure microphone quality or real cloud latency.

### Voice search and file freshness

With the same model and FFmpeg setup as the voice controls benchmark, run

```sh
ffmpeg -v error -f lavfi -i 'flite=text=search my notes for maple:voice=slt' -af apad=pad_dur=1.5 -ar 16000 -ac 1 search-notes.wav
python -m scripts.evaluate_voice_notes search-notes.wav
```

The evaluator uses a temporary folder. It checks the filename and excerpt, removes the fixture, then repeats the request to check for stale results. It records exact transcription separately from successful retrieval. With Vosk small English US 0.15 on Linux the first transcript contained “may pill”. A close alternate contained “maple”, which matched the file literally. The second search found no match. This is a development example with synthetic speech. Run `python -m unittest tests.test_local_notes` for cache, privacy and cancellation regressions. The similarity tests supply deterministic vectors and do not evaluate embedding-model quality.

### Local results on 13 December 2026

[Recorded cases, timings, coverage and model configuration](evaluations/memory-and-voice-2026-12-13.json) cover revision `624e993` on Linux. The full local run passed 466 tests with the two-turn speech fixtures enabled and Qt offscreen. The voice control benchmark passed 13 cases and the restart benchmark passed three recall questions. The note search needed an alternate transcription. The local planning checks passed 4 complete proposals, 6 first actions and 18 clarification dialogues. All 14 ambiguous turns asked a question without premature dispatch. Some routes are deterministic. Proposed tools were evaluated without carrying out desktop actions.

For the planning runs set `MODEL_NAME=qwen2.5:1.5b`, `JARVIS_LOCAL_PLANNER_TIMEOUT=20` and empty `GROQ_API_KEY` and `GEMINI_API_KEY`. Run `python -m scripts.evaluate_automation_plans`, `python -m scripts.evaluate_agent_planner` and the four clarification groups described above. Results are specific to these prompts, model, timeout and host.

### Dashboard startup when microphone input is unavailable

With JARVIS closed and loopback port 9999 free, run `python -m scripts.evaluate_desktop_lifecycle --cycles 10`. Each subprocess starts the real CLI in a temporary working directory, hides the sounddevice module, uses offscreen Qt and a dummy audio output, submits an empty-history question and closes the dashboard. Trials alternate normal and clap-gated startup. The evaluator checks the disabled TALK control, unavailable status, rendered response, lock release, named worker threads and process exit. A timeout or a nonzero exit fails the trial. Ready time runs from the beginning of the child evaluation to the first timer tick with a visible Qt window. Percentiles use nearest ranks on successful trials.

[Ten Linux trials](evaluations/desktop-lifecycle-2026-12-13.json) passed on Python 3.12.14 with `VOICE_MODEL_PATH` pointing to Vosk small English US 0.15. The median was 1.95 s and p95 was 2.36 s. A coverage run overlapped some trials. These measurements cover startup without microphone access. The physical Windows and audio acceptance checks remain open.

### Desktop verification after the approval, startup and launcher changes

[Local results at 712e707](evaluations/desktop-verification-712e707.json) include the merged source tree ID, coverage, offscreen Qt checks, speech fixtures and local Qwen planning results. All 493 tests passed without skips. Combined statement and branch coverage was 70.38%. The speech and planning runs used the identical tree at the PR head. The separate ten-cycle startup check used the preceding voice change in PR #88.

Run the targeted regressions with `python -m unittest tests.test_system_consent tests.test_voice_startup tests.test_windows_launch`. They use temporary files, simulated Windows APIs, a simulated microphone failure and a mocked cloud transport. To complete Windows acceptance, check an unambiguous installed shortcut and a duplicate name, decline one launch, verify the actual window after one approved launch, then test a normal close with an unsaved disposable document. Confirm the app can ask to save and that unrelated processes remain open. Use the full hardware checklist above for release decisions.

### Tool confirmation and regression results at 1b5b01a

[Local measurements and individual cases](evaluations/consent-1b5b01a.json) cover the merged tree for PRs #91–94. The Linux coverage process exited successfully after 524 tests with no skips. Combined statement and branch coverage was 71.53% for the packages selected by the coverage runner. Compilation, dependency consistency and the local MCP echo checks passed.

| Check | Observed result | Limits |
| --- | --- | --- |
| Stop during a 500 ms local provider delay | Median 23.10 ms to release the command gate. All five follow-ups finished before the delayed response with zero tool dispatches | Does not measure time to undo side effects |
| Qt startup and shutdown | 10/10 cycles passed. Median ready time 1.84 s and p95 2.58 s | Simulated unavailable microphone on Linux. Some trials overlapped speech checks |
| Qwen2.5 1.5B and deterministic routing | 4/4 complete proposals, 6/6 first actions and 18/18 dialogues. All 14 ambiguous turns requested clarification before dispatch | Fixed prompts and recorded actions |
| Vosk small English US 0.15 | 13/13 voice control cases and 3/3 recall cases passed. Note lookup recovered “maple” from an alternate transcription after the primary transcript said “may pill” | Synthetic speech |

To repeat the permission checks in a configured environment, use the speech fixture setup above for the full run and set Qt to offscreen. The FFmpeg conversion case needs the FFmpeg executable. The direct and routed refusal tests use local substitutes for remote services.

```sh
export QT_QPA_PLATFORM=offscreen
python -m unittest tests.test_outbound_consent tests.test_message_consent tests.test_transfer_consent tests.test_python_runner tests.test_model_and_system_agent tests.test_approval_dialog -v
python verify_mcp.py
python -m scripts.coverage_tests --artifacts artifacts
python -m coverage report
python -m scripts.evaluate_stop_latency --trials 5 --delay 0.5
python -m scripts.evaluate_desktop_lifecycle --cycles 10
```

For native verification on Windows, use disposable fixtures and a local recording service. Test No, timeout, Stop and window close before accepting a request. Check that no rejected request reaches the recorder. Compare approved JSON with the recorded body and verify the resolved recipient in the dialog. Confirm that refusing the second Python prompt leaves the interpreter unstarted. Existing credential, audio and installation checks remain open.

### Live service checks with disposable data

[Linux results at 0e7d1da](evaluations/live-services-0e7d1da.json) cover actual loopback protocols with scripted approval decisions. The mail sink accepted one synthetic message over authenticated STARTTLS. The approved MCP read returned the generated file contents. The denied n8n request produced no executions, then the approved request produced exactly one successful execution in the isolated database. An HTTP acknowledgment alone would not establish that result. The fixture uses Webhook and Edit Fields. It does not need an n8n Python task runner.

Run the harness as a **standalone process**. It temporarily replaces the approval subscriber, test service addresses and certificate trust in that process. It uses temporary directories for the local server state. The servers run with your OS permissions. Supply only trusted package directories. Do not run from a session with JARVIS already running.

The tested setup used Linux, Python 3.12, the project dependencies including MCP, OpenSSL, Node 24, aiosmtpd 1.4.6, @modelcontextprotocol/server-filesystem 2.4.3 and n8n 2.50.15. These are optional test dependencies. The n8n npm installation alone can need several GiB of free space. In an isolated test environment, install the following and run from the repository root.

```sh
export PYGAME_HIDE_SUPPORT_PROMPT=1
python -m pip install aiosmtpd==1.4.6
services="$(mktemp -d)"
npm install --prefix "$services" --legacy-peer-deps --ignore-scripts --no-audit --no-fund \
  @modelcontextprotocol/server-filesystem@2.4.3 n8n@2.50.15
npm rebuild --prefix "$services" sqlite3
python -m scripts.evaluate_loopback_services live.json --smtp \
  --filesystem "$services/node_modules/@modelcontextprotocol/server-filesystem" \
  --n8n "$services/node_modules/n8n"
```

Select individual services by omitting flags. The harness fails if the observed behavior differs from the expected denial, acceptance, content or execution count. The separate public download check fetched Python.org's robots.txt in a temporary directory, then compared the new file with a separate curl fetch. This public file can change.

These checks do not verify external mailbox delivery, a personal n8n installation, cloud AI accounts or production data. The local SMTP test uses a temporary self-signed certificate and an in-memory recipient with no forwarding.

### Supervised TALK measurements

With JARVIS closed, use a new filename for each test. First run
`python -m scripts.evaluate_microphone --check-only device.json`. This checks default
input support at mono PCM16, 16 kHz. Exit 2 indicates unavailable input or an
incomplete test. A supported format alone establishes no recognition score.

On the physical test PC, run `python -m scripts.evaluate_microphone --rounds 5 quiet.json`.
After local consent the microphone stays open until the test ends. Press Enter for
each trial and speak the displayed phrase after the cue. Repeat with a new output
file in typical background noise. Record hardware, distance and room conditions
separately. The six fixed prompts per round use the real TALK listener with a private
event bus, cloud STT disabled and no tool handlers. The JSON contains counts by
prompt, missed and unexpected interruptions, missing completions, duplicate events,
queue drops, PortAudio overflow events and thread shutdown. Audio and recognized
text are excluded. Exit 1 flags a mismatch, overflow or shutdown problem. Exit 0
for a completed session requires every expected command and interruption exactly
once, including silence of the command channel for “quiet”. This measures those
prompts only. Wake detection, speaker output and hands-free operation need separate tests.
