from __future__ import annotations

"""Hybrid voice input using Groq Whisper (online) and Vosk (offline)."""

import json
import threading
import io
import queue
import wave
import requests
import os
import time
from pathlib import Path
from typing import Callable, Optional

from utils.logger import get_logger
from utils.connectivity import is_online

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
    "play", "stop", "list", "create", "delete", "jarvis", "send", "kill",
    "text", "whatsapp", "message", "write", "start", "type"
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

class VoiceListener:
    def __init__(self, event_bus, *, pending_question: Callable[[], int | None] | None = None):
        self._event_bus = event_bus
        self._pending_question = pending_question
        self._voice_reply_to: int | None = None
        self._running = False
        self._thread: Optional[threading.Thread] = None
        
        # Audio buffering for online transcription
        self._audio_buffer = io.BytesIO()
        self._buffer_lock = threading.Lock()
        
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
        
        if self._event_bus:
            self._event_bus.subscribe("jarvis_wake", self._on_jarvis_wake)
            self._event_bus.subscribe("overlay_state", self._on_overlay_state)
            self._event_bus.subscribe("system_shutdown", self.stop)
        
        # Load Vosk Model once
        self.model = None
        self.rec = None
        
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
            logger.info("[VOICE] Hybrid engine initialized (Vosk + preparation for Groq).")
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to load Vosk model: %s", exc)

        # Load OpenWakeWord directly into VoiceListener to avoid sounddevice conflicts
        self._oww_model = None
        try:
            import openwakeword
            from openwakeword.model import Model as OWWModel
            # Models are provisioned separately; never download during app startup.
            self._oww_model = OWWModel(wakeword_models=[config.WAKE_MODEL_NAME], inference_framework="onnx")
            logger.info("[VOICE] OpenWakeWord model '%s' loaded.", config.WAKE_MODEL_NAME)
        except Exception as exc:
            logger.warning("[VOICE] OpenWakeWord failed to load: %s", exc)

    def _transcribe_online(self, audio_data: bytes) -> Optional[str]:
        """Send audio to Groq Whisper for high-accuracy transcription."""
        if not config.ALLOW_CLOUD_STT or not config.GROQ_API_KEY:
            return None
            
        try:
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
            logger.debug(f"[VOICE] Online transcription failed: {e}")
            return None

    def _on_jarvis_wake(self, payload: Optional[dict] = None):
        """Handle wake-up event by preparing for command input."""
        payload = payload or {}
        now = time.time()
        
        # 2-second Cooldown: prevent self-triggering loops if echo cancellation fails
        if self._listening_for_command or now - self._last_wake_time < 2.0:
            logger.debug("[VOICE] Wake ignored during active capture or cooldown")
            return
            
        self._last_wake_time = now
        logger.info("[VOICE] JARVIS WAKE signal received. Starting command listener...")
        
        self._voice_reply_to = self._pending_question() if self._pending_question else None
        self._listening_for_command = True
        # Begin the utterance timeout at activation, not object construction.
        self._silence_start_ts = now

        # Clear old audio buffer
        with self._buffer_lock:
            self._audio_buffer = io.BytesIO()
            
        # Acknowledge (skip if it was an internal relay to avoid loop)
        if payload.get("source") != "app_internal":
            from voice.tts_engine import speak
            speak("Yes, sir?")
        
    def _on_overlay_state(self, payload: dict):
        """Track if JARVIS is speaking to avoid hearing himself."""
        state = payload.get("state", "").lower()
        self._is_jarvis_speaking = (state == "speaking")
        if self._is_jarvis_speaking:
            self._last_speaking_ts = time.time()
        else:
            # Mark when he stopped for a short cooldown
            self._last_speaking_ts = time.time()

    def _callback(self, indata, frames, time_info, status):
        """Queue a short audio frame; ML and event handlers run on a worker."""
        try:
            self._audio_queue.put_nowait(bytes(indata))
        except queue.Full:
            self._dropped_frames += 1

    def _drain_audio(self):
        """Process microphone frames without blocking PortAudio."""
        while self._running or not self._audio_queue.empty():
            try:
                frame = self._audio_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._process_audio(frame)
            except Exception:
                logger.error("[VOICE] Audio processing failed", exc_info=True)
            finally:
                self._audio_queue.task_done()

    def _process_audio(self, audio_bytes: bytes):
        """Handle voice detection, recognition and event delivery in a worker thread."""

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

        reply_number = self._voice_reply_to
        self._last_audio_ts = time.time()
        
        # Offline recognition consumes frames directly. Retain a copy only for opted-in STT.
        if config.ALLOW_CLOUD_STT and config.GROQ_API_KEY:
            with self._buffer_lock:
                self._audio_buffer.write(audio_bytes)

        # Force flush if listening for too long (Phase 32)
        force_flush = False
        if time.time() - self._silence_start_ts > self._max_listen_time:
            logger.debug("[VOICE] Maximum phrase duration reached. Forcing transcription.")
            force_flush = True

        if not self.rec:
            return
        endpoint = self.rec.AcceptWaveform(audio_bytes)
        if endpoint or force_flush:
            # At the time limit Vosk may still have a partial hypothesis.
            result = json.loads(self.rec.Result() if endpoint else self.rec.FinalResult())
            offline_text = result.get("text", "").strip()
            
            # Extract full buffer and reset
            with self._buffer_lock:
                full_audio = self._audio_buffer.getvalue()
                self._audio_buffer = io.BytesIO()

            # Reset listening state before any cloud transcription begins.
            # An early cloud-return must never leave Jarvis stuck in listening mode.
            if self.ambient_mode:
                self._listening_for_command = False
            self._silence_start_ts = time.time()

            def process_voice():
                final_text = offline_text
                
                # Noise Gate: Only polish if we have some offline text or substantial audio
                if config.ALLOW_CLOUD_STT and config.GROQ_API_KEY and is_online():
                    # Skip polishing if Vosk heard nothing and we are just idling in ambient mode
                    if full_audio and (offline_text or len(full_audio) >= 32000):
                        online_text = self._transcribe_online(full_audio)
                        if online_text and len(online_text.strip()) > 2:
                            logger.info("[VOICE] Cloud STT completed (%d chars)", len(online_text))
                            final_text = online_text
                
                if self._event_bus:
                    self._event_bus.emit("command_complete")
                
                final_text = clean_text(final_text).strip()
                if not final_text or not self._event_bus:
                    return
                word = final_text.casefold().rstrip(".!?")
                if word in {"stop", "cancel", "abort", "quiet"}:
                    self._event_bus.emit("interrupt_tts")
                    if word != "quiet":
                        self._event_bus.emit("command_received", {"text": word, "source": "voice"})
                    return

                payload = {"text": final_text, "source": "voice"}
                if self._pending_question is not None:
                    payload["voice_reply_to"] = reply_number
                if not (any(k in final_text.lower() for k in COMMAND_KEYWORDS) or len(final_text.split()) > 2):
                    if reply_number is None:
                        logger.debug("[VOICE] Ignored partial speech (%d chars)", len(final_text))
                        return
                    payload["voice_reply_only"] = True
                logger.info("[VOICE] Command recognized (%d chars)", len(final_text))
                self._event_bus.emit("command_received", payload)

            # Process in background to not block the audio thread
            threading.Thread(target=process_voice, daemon=True).start()

    def _run(self):
        logger.info("[VOICE] Starting background hybrid voice listener.")
        try:
            with sd.RawInputStream(
                samplerate=16000,
                dtype='int16',
                channels=1,
                blocksize=1280, # Match OpenWakeWord's preference
                callback=self._callback
            ):
                while self._running:
                    sd.sleep(100)
        except Exception as exc:  # noqa: BLE001
            logger.error("[VOICE] Listener crashed or could not access microphone: %s", exc)
            # Try to list devices for the user in the logs
            try:
                devices = sd.query_devices()
                logger.info("[VOICE] Available audio devices:\n%s", devices)
            except Exception:
                pass
        finally:
            self._running = False

    def start(self):
        if self._running or self.model is None or self.rec is None:
            return
        if sd is None:
            logger.warning("[VOICE] sounddevice missing; voice listener disabled.")
            return
        self._running = True
        self._audio_worker = threading.Thread(
            target=self._drain_audio, name="voice-audio-worker", daemon=True
        )
        self._audio_worker.start()
        self._thread = threading.Thread(target=self._run, name="voice-listener-thread", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
        if self._audio_worker and self._audio_worker.is_alive() and self._audio_worker is not threading.current_thread():
            self._audio_worker.join(timeout=2.0)
        if self._dropped_frames:
            logger.warning("[VOICE] Dropped %d audio frames due to worker backlog", self._dropped_frames)
