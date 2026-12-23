from __future__ import annotations

"""Hybrid voice input using Groq Whisper (online) and Vosk (offline)."""

import json
import threading
import io
import queue
import wave
import requests
import time
from pathlib import Path
from typing import Callable, Optional

from memory.notes import notes_query
from core.direct_requests import direct_request
from utils.logger import get_logger
from voice.microphone import InputSelection, input_devices, input_settings

logger = get_logger(__name__)

try:
    import sounddevice as sd
except Exception as exc:  # noqa: BLE001
    sd = None
    logger.error("sounddevice is not available: %s", exc)

import config

try:
    from vosk import KaldiRecognizer, Model
except Exception as exc:  # noqa: BLE001
    KaldiRecognizer = None
    Model = None
    logger.error("Vosk is not available: %s", exc)

COMMAND_KEYWORDS = [
    "open", "close", "download", "search",
    "weather", "remember", "play", "stop", "list", "create", "delete", "jarvis", "send", "kill",
    "text", "whatsapp", "message", "write", "start", "type", "click", "press", "launch"
]

NOISE_BLACKLIST = [
    "stavros", "s tavros", "stavros stavros", "stravos"
]

def clean_text(text: str) -> str:
    text_lower = text.lower().strip()
    
    # Drop known noise
    for noise in NOISE_BLACKLIST:
        if noise in text_lower:
            logger.debug("[VOICE] Filtered blacklisted noise: %s", noise)
            return ""

    words = text_lower.split()
    
    # Handle single letters (spelling)
    if len(words) > 3 and all(len(w) == 1 for w in words):
        return "".join(words)
        
    # Handle excessive repetition (typical of background noise transcription)
    if len(words) > 4:
        word_counts = {}
        for w in words:
            word_counts[w] = word_counts.get(w, 0) + 1
        if any(count > len(words) * 0.6 for count in word_counts.values()):
            logger.debug("[VOICE] Filtered repetitive noise (%d chars)", len(text))
            return ""

    return text

_CONTROLS = {"stop", "cancel", "abort", "quiet", "stop everything", "kill task"}


def _control(text):
    words = " ".join(text.casefold().split()).rstrip(".!?").removeprefix("please ").removesuffix(" please")
    return words if words in _CONTROLS else None


def _command_like(text):
    words = text.casefold().split()
    return len(words) > 2 or direct_request(text) is not None or any(word.strip(".,!?") in COMMAND_KEYWORDS for word in words)


def _close_alternatives(options, max_gap=1):
    score = options[0].get("confidence")
    for option in options[1:4]:
        other = option.get("confidence")
        if type(score) in (float, int) and type(other) in (float, int) and 0 <= score - other <= max_gap:
            yield option.get("text", "")


def _offline_result(result, *, answering=False):
    """Only a close, standalone control can override a short non-command.

    Vosk n-best confidence values are ranking scores, not probabilities.
    Never promote an alternative to an executable tool request.
    """
    options = result.get("alternatives") or []
    if not options:
        return result.get("text", "").strip()
    best = options[0]
    text = best.get("text", "").strip()
    if not text or _control(text) or _command_like(text):
        return text
    for candidate in _close_alternatives(options):
        word = _control(candidate)
        if word in ("cancel", "abort", "stop", "quiet"):
            return word
    # A single unbound non-command may be a clipped Stop. Only the exact
    # interrupt can be rescued here, never an action or an answer to a prompt.
    if not answering and len(text.split()) == 1:
        for candidate in _close_alternatives(options, max_gap=2):
            if candidate.strip().casefold() == "stop":
                return "stop"
    return text


def _input_devices():
    return input_devices(sd)


def _audio_error_code(exc):
    # PortAudioError also carries a device description and host error text.
    # Keep only the bounded numeric code for display and diagnostics.
    if type(exc).__name__ == "PortAudioError" and len(exc.args) >= 2:
        code = exc.args[1]
        if type(code) is int and -10000 <= code < -9000:
            return code
    return None


class VoiceListener:
    def __init__(self, event_bus, *, pending_question: Callable[[], int | None] | None = None):
        self._event_bus = event_bus
        self._pending_question = pending_question
        self._voice_reply_to: int | None = None
        self._running = False
        self._thread: Optional[threading.Thread] = None
        
        # Audio buffering for online transcription
        self._audio_buffer = io.BytesIO()
        self._buffer_lock = threading.RLock()
        self._generation = 0
        self._closed = False
        self._cloud_slot = threading.BoundedSemaphore(1)
        self._mic_status = "idle"
        self._mic_error = None
        self._last_callback = 0.0
        self._stalled = False
        self._input_devices = {}
        self._input_device = None
        self._oww_model = None
        self._upload_active = False
        self._state_revision = 0
        
        # Ambient Wake Word Integration (Phase 20)
        self.ambient_mode = True # Always listen for wake word
        self._listening_for_command = False
        
        self._is_jarvis_speaking = False
        self._last_wake_time = 0.0  # Cooldown tracker (Phase 32)
        self._last_audio_ts = time.time()
        self._last_speaking_ts = 0.0  # Echo suppression (Phase 32)
        self._silence_start_ts = time.time()
        self._max_listen_time = 7.0  # Maximum time measured from each wake event
        # Audio must be processed outside PortAudio's real-time callback.
        self._audio_queue = queue.Queue(maxsize=32)
        self._audio_worker: Optional[threading.Thread] = None
        self._dropped_frames = 0
        self._input_overflows = 0
        
        if self._event_bus:
            self._event_bus.subscribe("jarvis_wake", self._on_jarvis_wake)
            self._event_bus.subscribe("overlay_state", self._on_overlay_state)
            self._event_bus.subscribe("system_shutdown", self.stop)
            self._event_bus.subscribe("voice_change_input", self._change_input)
            self._event_bus.subscribe("voice_retry", self._retry_microphone)
            self._event_bus.subscribe("interrupt_autonomy", self._cancel_capture)
        
        # Load Vosk Model once
        self.model = None
        self.rec = None
        self._captures_since_refresh = 0

        if Model is None:
            logger.error("Vosk dependency missing; cannot initialize VoiceListener.")
            return
            
        try:
            # Find model folder
            voice_dir = Path(__file__).resolve().parent
            project_root = voice_dir.parent
            model_path = Path(config.VOICE_MODEL_PATH).expanduser()
            if not model_path.is_absolute():
                model_path = project_root / model_path
            if not model_path.is_dir():
                model_alt = project_root / "vosk-model-small-en-us-0.15"
                if model_alt.is_dir():
                    model_path = model_alt
                else:
                    logger.warning("[VOICE] Vosk model missing at '%s'. Text UI remains available.", model_path)
                    self.model = None
                    self.rec = None
                    return
            
            self.model = Model(str(model_path))
            self.rec = KaldiRecognizer(self.model, 16000)
            self.rec.SetMaxAlternatives(4)
            logger.info("[VOICE] Hybrid engine initialized (Vosk + preparation for Groq).")
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to load Vosk model: %s", exc)

        if not config.WAKE_MODEL_NAME:
            logger.info("[VOICE] Manual activation enabled. Use TALK for voice commands.")
            return

        # Load OpenWakeWord directly into VoiceListener to avoid sounddevice conflicts
        try:
            import openwakeword
            from openwakeword.model import Model as OWWModel
            # Models are provisioned separately; never download during app startup.
            self._oww_model = OWWModel(wakeword_models=[config.WAKE_MODEL_NAME], inference_framework="onnx")
            logger.info("[VOICE] OpenWakeWord model '%s' loaded.", config.WAKE_MODEL_NAME)
        except Exception as exc:
            logger.warning("[VOICE] OpenWakeWord failed to load: %s", exc)

    def _publish_state(self, notice=None):
        """Serialize mic state changes without sending private audio or transcripts."""
        with self._buffer_lock:
            if not self._event_bus:
                return
            ready = self._mic_status == "ready" and not self._closed
            label = {
                "idle": "Mic inactive", "starting": "Starting microphone…",
                "model": "Voice unavailable • check the Vosk model",
                "device": ("Microphone unavailable • check input and privacy settings" if sd is not None
                           else "Microphone unavailable • audio backend missing"),
                "switching": "Releasing microphone…",
                "stopped": "Mic off",
            }.get(self._mic_status, "Mic active • " + ("wake word or TALK" if self._oww_model else "TALK only"))
            if self._mic_status == "device" and self._mic_error is not None:
                label = f"Mic unavailable (PortAudio {self._mic_error}) • choose input"
            if self._mic_status == "device" and self._stalled:
                label = "Mic stopped sending audio • choose input or retry"
            if ready and self._input_device is not None:
                label += f" • input {self._input_device}"
            if self._listening_for_command:
                label = "Listening • " + ("cloud enabled" if config.ALLOW_CLOUD_STT and config.GROQ_API_KEY else "local only")
            if self._upload_active:
                label += "  |  Voice upload to Groq"
            self._state_revision += 1
            self._event_bus.emit("voice_state", {
                "label": label, "available": ready and not self._listening_for_command,
                "revision": self._state_revision, "notice": notice,
                "can_change": ready and not self._listening_for_command and not self._upload_active,
                "retry": self._mic_status == "device" and sd is not None and not self._closed,
                "inputs": self._input_devices.copy() if self._mic_status == "device" else {},
            })

    def _transcribe_online(self, audio_data: bytes, *, generation=None) -> Optional[str]:
        """Upload only a current clip after the dashboard has displayed a notice."""
        with self._buffer_lock:
            if (not self._event_bus or self._closed or generation != self._generation
                    or not config.ALLOW_CLOUD_STT or not config.GROQ_API_KEY):
                return None
            notice = {"done": threading.Event(), "displayed": False}
            self._upload_active = True
            self._publish_state(notice)
        try:
            if not notice["done"].wait(0.75) or not notice["displayed"]:
                return None
            # Wrap in WAV format for API
            buffer = io.BytesIO()
            with wave.open(buffer, 'wb') as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2) # 16-bit
                wf.setframerate(16000)
                wf.writeframes(audio_data)
            
            buffer.seek(0)
            
            files = {
                'file': ('audio.wav', buffer, 'audio/wav')
            }
            data = {
                'model': 'whisper-large-v3',
                'response_format': 'json'
            }
            headers = {
                'Authorization': f'Bearer {config.GROQ_API_KEY}'
            }
            
            with self._buffer_lock:
                if (self._closed or generation != self._generation
                        or not config.ALLOW_CLOUD_STT or not config.GROQ_API_KEY):
                    return None
            response = requests.post(
                'https://api.groq.com/openai/v1/audio/transcriptions',
                headers=headers,
                files=files,
                data=data,
                timeout=5,
                allow_redirects=False,
            )
            
            if response.status_code == 200:
                result = response.json()
                return result.get('text', '').strip()
            else:
                logger.debug("[VOICE] Groq transcription returned HTTP %d", response.status_code)
                return None
        except Exception as e:
            logger.debug("[VOICE] Online transcription failed (%s)", type(e).__name__)
            return None
        finally:
            with self._buffer_lock:
                self._upload_active = False
                self._publish_state()

    def _cancel_capture(self, *_args):
        """Invalidate pending transcription, including replies still in flight."""
        with self._buffer_lock:
            self._generation += 1
            self._listening_for_command = False
            self._voice_reply_to = None
            self._audio_buffer = io.BytesIO()
            self._publish_state()

    def _reset_recognizer(self):
        """Recycle decoder state between utterances while keeping the model loaded."""
        if self.model is not None and self._captures_since_refresh >= 64:
            try:
                fresh = KaldiRecognizer(self.model, 16000)
                fresh.SetMaxAlternatives(4)
                self.rec = fresh
            except Exception as exc:
                logger.warning("[VOICE] Decoder refresh unavailable (%s)", type(exc).__name__)
            self._captures_since_refresh = 0
        self.rec.Reset()
        self._captures_since_refresh += 1

    def _on_jarvis_wake(self, payload: Optional[dict] = None):
        """Start one capture. A second wake cannot replace a pending answer."""
        payload = payload or {}
        now = time.time()
        with self._buffer_lock:
            if self._mic_status not in {"idle", "ready"}:
                return
            if self._closed or not self.rec or self._listening_for_command:
                return
            if payload.get("source") == "system_activation":
                return
            if payload.get("source") != "app_internal" and now - self._last_wake_time < 2.0:
                return
            self._last_wake_time = now
            self._generation += 1
            self._voice_reply_to = self._pending_question() if self._pending_question else None
            self._silence_start_ts = now
            self._audio_buffer = io.BytesIO()
            self._reset_recognizer()
            self._listening_for_command = True
            self._publish_state()

        # Acknowledge (skip if it was an internal relay to avoid loop)
        if payload.get("source") != "app_internal":
            from voice.tts_engine import speak
            speak("Yes, sir?")
        
    def _on_overlay_state(self, payload: dict):
        """Track if JARVIS is speaking to avoid hearing himself."""
        state = payload.get("state", "").lower()
        speaking = state == "speaking"
        # Only a transition out of speech needs an echo cooldown. Silent UI
        # updates can occur immediately before a reply or a Stop command.
        if self._is_jarvis_speaking and not speaking:
            self._last_speaking_ts = time.time()
        self._is_jarvis_speaking = speaking

    def _callback(self, indata, frames, time_info, status):
        """Queue a short audio frame; ML and event handlers run on a worker."""
        if frames > 0:
            self._last_callback = time.monotonic()
        if status and getattr(status, "input_overflow", False):
            self._input_overflows += 1
        try:
            self._audio_queue.put_nowait((self._generation, bytes(indata)))
        except queue.Full:
            self._dropped_frames += 1

    def _drain_audio(self):
        """Process microphone frames without blocking PortAudio."""
        while self._running or not self._audio_queue.empty():
            try:
                generation, frame = self._audio_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._process_audio(frame, generation)
            except Exception:
                logger.error("[VOICE] Audio processing failed", exc_info=True)
            finally:
                self._audio_queue.task_done()

    def _process_audio(self, audio_bytes: bytes, queued_generation: int | None = None):
        """Handle voice detection, recognition and event delivery in a worker thread."""

        if self._closed or (queued_generation is not None and queued_generation != self._generation):
            return

        # ── Voice Barge-In Detection ──────────────────────────
        # If Jarvis is speaking and the user starts talking loudly,
        # interrupt Jarvis immediately for a natural conversation flow.
        now = time.time()
        if self._is_jarvis_speaking:
            try:
                import numpy as np
                audio_array = np.frombuffer(audio_bytes, dtype=np.int16)
                rms = np.sqrt(np.mean(audio_array.astype(np.float32) ** 2))
                # Threshold tuned to ignore speaker bleed but catch real speech
                if rms > 1500:
                    logger.info("[VOICE] Barge-in detected (RMS=%.0f). Interrupting Jarvis.", rms)
                    if self._event_bus:
                        self._event_bus.emit("interrupt_tts")
                    self._last_speaking_ts = now
                    self._is_jarvis_speaking = False
                    # Fall through to process this audio as a new command
                else:
                    return  # Normal echo cancellation — ignore quiet audio
            except Exception:
                return

        # Echo Cancellation: Short grace period after Jarvis stops speaking
        if now - self._last_speaking_ts < 0.3:
            return

        if self.ambient_mode and not self._listening_for_command:
            if self._oww_model:
                import numpy as np
                audio_array = np.frombuffer(audio_bytes, dtype=np.int16)
                try:
                    prediction = self._oww_model.predict(audio_array)
                    for model_name, score in prediction.items():
                        if score > 0.5:
                            logger.info("[VOICE] OpenWakeWord detected '%s' (score=%.3f)", model_name, score)
                            self._oww_model.reset()
                            
                            # Fire wake word sequence
                            if self._event_bus:
                                self._event_bus.emit("interrupt_tts")
                                self._event_bus.emit("jarvis_wake")
                                self._event_bus.emit("overlay_state", {"state": "listening", "text": "Hey Jarvis!"})
                            
                            # Play activation sound
                            try:
                                from utils.notifications import notify
                                notify("🎤 Jarvis Activated", "Listening for your command...")
                            except Exception:
                                pass
                            return
                except Exception as e:
                    logger.error("[Voice] OpenWakeWord predict error: %s", e)

            # Drop audio if wake word hasn't triggered
            return

        with self._buffer_lock:
            if queued_generation is not None and queued_generation != self._generation:
                return
            if self._closed or not self.rec or (self.ambient_mode and not self._listening_for_command):
                return
            generation = self._generation
            reply_number = self._voice_reply_to
            self._last_audio_ts = now
            if config.ALLOW_CLOUD_STT and config.GROQ_API_KEY:
                self._audio_buffer.write(audio_bytes)
            endpoint = self.rec.AcceptWaveform(audio_bytes)
            if not endpoint and now - self._silence_start_ts <= self._max_listen_time:
                return

            raw = self.rec.Result() if endpoint else self.rec.FinalResult()
            full_audio = self._audio_buffer.getvalue()
            self._audio_buffer = io.BytesIO()
            if self.ambient_mode:
                self._listening_for_command = False
            self._silence_start_ts = now
            self._publish_state()

        note_terms = []
        try:
            result = json.loads(raw)
            offline_text = _offline_result(result, answering=reply_number is not None)
            if notes_query(offline_text) and result.get("alternatives"):
                note_terms = [term for option in _close_alternatives(result["alternatives"])
                              if (term := notes_query(option))]
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            logger.warning("[VOICE] Invalid local transcript")
            offline_text = ""
            full_audio = b""

        def deliver(text):
            # Serialize delivery with Stop and wake. EventBus may synchronously
            # route a voice stop back to _cancel_capture, hence the RLock.
            with self._buffer_lock:
                if self._closed or generation != self._generation or not self._event_bus:
                    return
                self._event_bus.emit("command_complete")
                if generation != self._generation:
                    return
                self._deliver_transcript(text, reply_number, note_terms)

        # Never send a locally understood interrupt to a network service.
        eligible = full_audio and (offline_text or len(full_audio) >= 32000)
        if (_control(offline_text) or notes_query(offline_text) is not None or direct_request(offline_text)
                or not eligible or not self._cloud_slot.acquire(blocking=False)):
            deliver(offline_text)
            return

        def transcribe():
            text = offline_text
            try:
                with self._buffer_lock:
                    if self._closed or generation != self._generation:
                        return
                online = self._transcribe_online(full_audio, generation=generation)
                if online and len(online.strip()) > 2 and clean_text(online).strip():
                    text = online
            except Exception as exc:
                logger.debug("[VOICE] Using local transcript (%s)", type(exc).__name__)
            finally:
                self._cloud_slot.release()
            deliver(text)

        try:
            threading.Thread(target=transcribe, name="voice-transcription", daemon=True).start()
        except (OSError, RuntimeError):
            self._cloud_slot.release()
            deliver(offline_text)

    def _deliver_transcript(self, text, reply_number, note_terms):
        text = clean_text(text).strip()
        if not text:
            return
        word = _control(text)
        if word:
            self._event_bus.emit("interrupt_tts")
            if word != "quiet":
                self._event_bus.emit("command_received", {"text": word, "source": "voice"})
            return

        payload = {"text": text, "source": "voice"}
        if note_terms:
            payload["voice_note_terms"] = note_terms
        if self._pending_question is not None:
            payload["voice_reply_to"] = reply_number
        if not _command_like(text):
            if reply_number is None:
                return
            payload["voice_reply_only"] = True
        logger.info("[VOICE] Command recognized (%d chars)", len(text))
        self._event_bus.emit("command_received", payload)

    def _run(self):
        logger.info("[VOICE] Starting background hybrid voice listener.")
        try:
            selected = None
            if self._input_device is not None:
                selected = InputSelection(self._input_device, *self._input_devices[self._input_device])
            settings = input_settings(sd, selected, devices=_input_devices() if selected else None)
            if self._closed:
                return
            with sd.RawInputStream(
                blocksize=1280,  # Match OpenWakeWord's preference
                callback=self._callback,
                **settings,
            ) as stream:
                with self._buffer_lock:
                    if not self._running:
                        return
                    self._last_callback = time.monotonic()
                    self._mic_status = "ready"
                    self._publish_state()
                while self._running and stream.active:
                    sd.sleep(100)
                    # Some drivers leave stream.active true after the device stalls.
                    if self._running and time.monotonic() - self._last_callback > 2.0:
                        self._stalled = True
                        break
        except Exception as exc:
            self._mic_error = _audio_error_code(exc)
            logger.error("[VOICE] Microphone failed (%s, code=%s)", type(exc).__name__, self._mic_error)
        finally:
            # Invalidate queued audio before enumerating devices, which can be slow.
            with self._buffer_lock:
                self._running = False
                if not self._closed:
                    self._mic_status = "switching"
                    self._cancel_capture()
            inputs = _input_devices() if not self._closed else {}
            # Avoid offering Retry while the previous audio queue is still draining.
            if self._audio_worker and self._audio_worker.is_alive():
                self._audio_worker.join(timeout=0.5)
            with self._buffer_lock:
                self._input_devices = inputs
                self._mic_status = "stopped" if self._closed else "device"
                self._publish_state()

    def _change_input(self):
        """Release the live stream off the UI thread. Retry opens the new input."""
        with self._buffer_lock:
            if (self._closed or not self._running or self._mic_status != "ready"
                    or self._listening_for_command or self._upload_active):
                return
            self._mic_status = "switching"
            self._running = False
            self._cancel_capture()

    def _retry_microphone(self, device=None):
        """Only open the requested input after an explicit retry and worker shutdown."""
        with self._buffer_lock:
            if self._closed or self._running or self._mic_status != "device" or sd is None:
                return
            if any(worker and worker.is_alive() for worker in (self._thread, self._audio_worker)):
                return
            if device is not None and (type(device) is not int or device not in self._input_devices):
                return
            selected = InputSelection(device, *self._input_devices[device]) if device is not None else None
            self.start(selection=selected)

    def start(self, *, selection=None):
        if self._running:
            return
        if self.model is None or self.rec is None or sd is None:
            self._mic_status = "model" if self.model is None or self.rec is None else "device"
            self._publish_state()
            return
        self._input_device = None if selection is None else selection.index
        if selection is not None:
            self._input_devices = {selection.index: (selection.name, selection.host)}
        self._stalled = False
        self._closed = False
        self._running = True
        self._mic_error = None
        self._mic_status = "starting"
        self._publish_state()
        try:
            self._audio_worker = threading.Thread(
                target=self._drain_audio, name="voice-audio-worker", daemon=True
            )
            self._audio_worker.start()
            self._thread = threading.Thread(target=self._run, name="voice-listener-thread", daemon=True)
            self._thread.start()
        except (OSError, RuntimeError):
            self._running = False
            self._mic_status = "device"
            self._cancel_capture()

    def stop(self, *_args):
        with self._buffer_lock:
            self._closed = True
            self._mic_status = "stopped"
            self._running = False
            self._cancel_capture()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
        if self._audio_worker and self._audio_worker.is_alive() and self._audio_worker is not threading.current_thread():
            self._audio_worker.join(timeout=2.0)
        if self._dropped_frames:
            logger.warning("[VOICE] Dropped %d audio frames due to worker backlog", self._dropped_frames)
