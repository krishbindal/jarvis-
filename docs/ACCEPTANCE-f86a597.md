# JARVIS acceptance results through f86a597

**Hardware acceptance remains open.** This Linux workspace had zero input devices and no Windows host. The results support specific local workflows. They do not establish a production rating, real microphone accuracy or a complete security boundary.

[Application results](evaluations/acceptance-f86a597.json) · [Voice measurements](evaluations/voice-replay-e21be34.json) · [Service fixtures](evaluations/live-services-0e7d1da.json) · [Windows checklist](RELEASE_READINESS.md#manual-windows-acceptance-test-complete-with-real-measured-results)

## What ran

| Check | Observed outcome | Scope |
| --- | --- | --- |
| Full local suite at `f86a597` | 563 passed, 0 skipped, 0 failures or errors. Combined statement and branch coverage 73.05% | Clean worktree, Linux, Python 3.12.14, Qt offscreen, speech fixtures enabled |
| Desktop lifecycle | 10/10 clean exits. Median ready time 1.94 s, p95 2.58 s | Alternating normal and clap-gated starts, simulated unavailable input and dummy output |
| Stop during an outstanding request | All 5 follow-ups finished before the delayed response, 0 tools dispatched. Command handler released in 21.88–23.82 ms | Local HTTP fixture delayed 500 ms. Timing begins after the Stop command is submitted |
| Browser read at `0da2b81` | Server received only the document and redirect requests. No denied page, redirect destination, script request or image request | Playwright 1.66.0 with Debian Chromium 156.0.8078.79 using a temporary browser. Limited to the explicit read operation |
| Wikipedia | Denial returned `approval_required`. Approved Ada Lovelace lookup returned three attributed excerpts. Direct page checks all returned HTTP 403 | API retrieval only. Individual pages and claims remain unverified |
| Local service integration at `0e7d1da` | One successful n8n execution, one authenticated STARTTLS delivery to a test sink and one exact filesystem MCP read. Denials prevented the tested effects | Isolated services and scripted approvals with synthetic data. No production email, n8n instance or external account |
| Public HTTPS download | Python.org robots.txt matched the independent curl download, 537 bytes. Denial created no files | One public object |

## Speech and stability

The baseline uses the listener at `be5a360`, identical to `02a430d`. The candidate uses `e21be34`. It keeps the model loaded, replaces the decoder every 64 activations and widens the alternative score margin only for an exact Stop against an unbound single-word non-command. The merged version also tracks device overflow events.

| Input | Baseline | Candidate |
| --- | ---: | ---: |
| Mini Speech Commands, exact Stop | 905/1,000 | 918/1,000 |
| Other words, any interruption | 2/7,000 | 0/7,000 |
| Other words, any command event | 13/7,000 | 9/7,000 |
| Additional speakers, exact Stop | 162/176 | 161/176 |
| Additional speakers, other words, any interruption | 1/1,770 | 0/1,770 |
| Additional speakers, other words, any command event | 4/1,770 | 4/1,770 |
| Background clips, any command or interruption | 0/408 | 0/408 |
| Paced synthetic replay | 450/450 over 30 minutes | 225/225 over 15 minutes |
| Resident memory at 15 minutes | 241.78 MiB | 229.98 MiB |
| Maximum observed queue depth | 2/32 | 11/32 |

The first dataset informed development. The second excluded every speaker ID found in the first, leaving 73 speakers. The candidate missed one more Stop on that second set. Replaying with only decoder refresh recognized 158/176 and with only the wider margin recognized 162/176. These diagnostic runs reuse the second set. There is no demonstrated general gain in speech accuracy.

Each recorded clip received a forced TALK activation and 1.5 seconds of appended silence. An exact Stop requires one Stop command and one interrupt. Missing endpoints count against recall. Among the additional speakers the candidate missed five Stop endpoints. Other-word command events are false activations even when they do not interrupt speech. No executor was connected.

Both paced runs used 80 ms frames and one synthetic phrase every four seconds through the listener queue. Both workers joined and neither dropped frames. The baseline ended at 251.23 MiB. Concurrent workloads differed. The candidate still grew from 186.45 to 229.98 MiB. The runs establish neither an upper memory bound nor all-day stability. The candidate passed 13 synthetic voice controls and three recall cases. The note search recovered “maple” from an alternative after the primary transcript said “may pill”.

## Planning and permissions

With local Qwen 2.5 1.5B and concurrent speech processing, the initial run passed 2/4 full plans and 5/6 first actions. Automation ignored the configured 20-second timeout and timed out twice at 10 seconds. The agent planner already used 20 seconds and also timed out once. The repeat with less concurrent load passed 4/4 and 6/6. Both runs passed 18/18 clarification dialogues and requested clarification on all 14 ambiguous turns with no premature dispatch. Some routes are deterministic. Executors recorded proposals without performing desktop operations.

A controlled HTTP comparison with one request per version and a 10.25-second response delay isolated the automation bug. At the same configured 20 seconds, `5f22c7f` timed out after 10.012 seconds and the fixed adapter received the response after 10.253 seconds. The configuration controls individual requests. The separate agent dispatch deadline still applies.

Local model requests now refuse redirects and ignore environment proxies. Missing or malformed completion flags fail validation. Generated skill proposals require separate review of the model request and the inert draft. Other changes cover plugin arguments, browser reads, research, timers, Instagram, media conversion, webcam capture and maintenance. Installed Python plugins still run with the user's privileges. These checks do not sandbox them. Native dialogs, real camera capture, Word conversion, physical focus changes, speaker interruption and credentialed cloud paths remain open.

## Reproduce

Use a fresh directory for results. Install project dependencies, Vosk 0.3.45, the small US English 0.15 model, FFmpeg with Flite and Playwright Chromium. Configure the speech fixtures as described in the [release checklist](RELEASE_READINESS.md). The following shell commands assume the project root and a configured Python environment.

```bash
export QT_QPA_PLATFORM=offscreen JARVIS_ALLOW_CLOUD_STT=0
export VOICE_MODEL_PATH=/absolute/path/to/vosk-model-small-en-us-0.15
export GROQ_API_KEY='' GEMINI_API_KEY=''
python -m scripts.coverage_tests --artifacts artifacts
python -m scripts.evaluate_desktop_lifecycle --cycles 10
python -m scripts.evaluate_browser_consent
python -m scripts.evaluate_stop_latency --trials 5 --delay 0.5
JARVIS_LOCAL_PLANNER_TIMEOUT=20 python -m scripts.evaluate_planner_timeout
python -m scripts.evaluate_voice_controls
python -m scripts.evaluate_voice_soak --minutes 30 paced.json
```

For the model runs, serve the `qwen2.5:1.5b` model locally through Ollama. Leave the cloud keys empty.

```bash
export MODEL_NAME=qwen2.5:1.5b JARVIS_LOCAL_PLANNER_TIMEOUT=20
python -m scripts.evaluate_automation_plans
python -m scripts.evaluate_agent_planner
for group in development heldout freeform validation
do
    python -m scripts.evaluate_clarification "$group" "$group.json"
done
```

Recorded speech comes from Pete Warden's [Speech Commands](https://arxiv.org/abs/1804.03209) dataset under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The scripts verify the archive digests and read clips without extracting them.

```bash
curl -fLO https://storage.googleapis.com/download.tensorflow.org/data/mini_speech_commands.zip
curl -fLO https://storage.googleapis.com/download.tensorflow.org/data/speech_commands_test_set_v0.02.tar.gz
python -m scripts.evaluate_spoken_stop mini_speech_commands.zip development-stop.json
python -m scripts.evaluate_stop_holdout mini_speech_commands.zip speech_commands_test_set_v0.02.tar.gz additional-stop.json
```

To compare historical listeners, use separate disposable checkouts at `be5a360` and `e21be34`. Copy only the three evaluation scripts for paced replay, recorded Stop and additional speakers from `35da39f` into each checkout. Run in fresh processes with the same model and archives. Use 15 minutes for the original candidate replay or 30 minutes for a new matched-duration comparison.

The next hardware trial is the [supervised TALK evaluation](RELEASE_READINESS.md#supervised-talk-measurements) on a Windows machine with a microphone. Include quiet and noisy sessions, a full device soak, sleep and resume, and an independent record of unintentional activations.
