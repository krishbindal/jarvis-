from __future__ import annotations

"""Jarvis-themed UI with command emission and logging."""

import os
from PySide6.QtCore import Qt, QTimer, QPoint, Signal, Slot, QObject
from PySide6.QtGui import QColor, QFont, QPalette, QPainter, QPen, QLinearGradient, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QInputDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QGraphicsDropShadowEffect,
    QMessageBox,
)

from utils import EventBus
from utils.system_context import get_system_stats
from utils.logger import get_logger
import math

logger = get_logger(__name__)

# UI Constants
ACCENT = "#00ffff"
NEON_GLOW = "rgba(0, 255, 255, 120)"

class SignalBridge(QObject):
    """Bridge for thread-safe EventBus communication."""
    toggle_signal = Signal()
    result_signal = Signal(dict)
    stream_signal = Signal(dict)
    cinematic_signal = Signal(dict)
    progress_signal = Signal(dict)
    voice_signal = Signal(object)
    approval_signal = Signal(dict)
    approval_closed_signal = Signal(str)

class JarvisWindow(QMainWindow):
    """Modern, Glassmorphism-themed window for JARVIS-X."""

    def __init__(self, event_bus: EventBus) -> None:
        super().__init__()
        self._closed = False
        self._events = event_bus
        self.setWindowTitle("JARVIS-X")
        self.setMinimumSize(980, 700)
        self.resize(1180, 800)
        
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        
        # Signals Bridge (more robust for experimental PySide6/Python environments)
        self.signals = SignalBridge(self)
        self.signals.toggle_signal.connect(self._toggle_window)
        self.signals.result_signal.connect(self._on_command_result)
        self.signals.stream_signal.connect(self._on_stream_output)
        self.signals.cinematic_signal.connect(self._on_cinematic_log)
        self.signals.progress_signal.connect(self._on_command_progress)
        self._voice_revision = -1
        self.signals.voice_signal.connect(self._on_voice_state)
        self._approval_boxes = {}
        self.signals.approval_signal.connect(self._on_action_approval)
        self.signals.approval_closed_signal.connect(self._dismiss_approval)

        self._build_layout()
        self._load_styles()

        self._bus_handlers = []
        if self._events:
            for event_name, callback in (
                ("toggle_main_window", self.signals.toggle_signal.emit),
                ("command_result", self.signals.result_signal.emit),
                ("stream_output", self.signals.stream_signal.emit),
                ("cinematic_log", self.signals.cinematic_signal.emit),
                ("command_progress", self.signals.progress_signal.emit),
                ("voice_state", self.signals.voice_signal.emit),
                ("action_approval_requested", self.signals.approval_signal.emit),
                ("action_approval_closed", self.signals.approval_closed_signal.emit),
            ):
                self._events.subscribe(event_name, callback)
                self._bus_handlers.append((event_name, callback))
        self._drag_pos = QPoint()
        self._streaming = False
        from core.action_policy import get_action_approvals
        get_action_approvals().set_ui_ready(True)
        self._reminder_timer = QTimer(self)
        self._reminder_timer.setSingleShot(True)
        self._reminder_timer.timeout.connect(self._show_due_reminders)
        self._reminder_timer.start(500)

    def _show_due_reminders(self):
        import sqlite3
        from memory.dashboard_reminders import claim_due
        if self._closed:
            return
        if not self.isVisible() or self.isMinimized():
            self._reminder_timer.start(2000)
            return
        try:
            labels, wait = claim_due()
        except (sqlite3.Error, ValueError, OverflowError, OSError):
            self._reminder_timer.start(5000)
            return
        for label in labels:
            self._append_log(f"SAVED REMINDER > {label}")
        if wait is not None:
            self._reminder_timer.start(max(100, math.ceil(wait * 1000)))

    def _load_styles(self) -> None:
        qss_path = os.path.join(os.path.dirname(__file__), "styles.qss")
        try:
            with open(qss_path, encoding="utf-8") as f:
                self.setStyleSheet(f.read())
        except (OSError, UnicodeError):
            logger.warning("Dashboard stylesheet unavailable. Using basic colors.")
            self.setStyleSheet("QMainWindow, QWidget#CentralWidget {background-color: #08111E;} "
                               "QLabel {color: #E8F4F8;}")

    def _build_layout(self) -> None:
        """Build a readable dashboard, without inventing connection/readiness data."""
        import config

        self.central = QWidget()
        self.central.setObjectName("CentralWidget")
        self.setCentralWidget(self.central)

        layout = QVBoxLayout(self.central)
        layout.setSpacing(14)
        layout.setContentsMargins(26, 22, 26, 22)

        # Header / drag area, with real window controls.
        header = QHBoxLayout()
        brand = QVBoxLayout()
        brand.setSpacing(2)
        self.title_label = QLabel("J A R V I S   /   X")
        self.title_label.setObjectName("Title")
        brand.addWidget(self.title_label)
        subtitle = QLabel("YOUR DESKTOP COPILOT   •   ACTIONS WITH ACCOUNTABILITY")
        subtitle.setObjectName("Subtitle")
        brand.addWidget(subtitle)
        header.addLayout(brand)
        header.addStretch()

        header_hint = QLabel("LOCAL MODELS ONLY" if config.LOCAL_MODELS_ONLY else "CONFIGURED MODELS")
        header_hint.setObjectName("HeaderHint")
        header.addWidget(header_hint)

        minimize = QPushButton("—")
        minimize.setObjectName("WindowControl")
        minimize.setToolTip("Minimize Jarvis")
        minimize.setFixedSize(36, 34)
        minimize.clicked.connect(self.showMinimized)
        header.addWidget(minimize)

        close_btn = QPushButton("×")
        close_btn.setObjectName("WindowClose")
        close_btn.setToolTip("Close Jarvis safely")
        close_btn.setFixedSize(36, 34)
        close_btn.clicked.connect(self.close)
        header.addWidget(close_btn)
        layout.addLayout(header)

        # Primary surface: system HUD and factual privacy / execution state.
        surface = QHBoxLayout()
        surface.setSpacing(14)

        hero = QFrame()
        hero.setObjectName("HeroPanel")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(20, 18, 20, 12)
        hero_layout.setSpacing(8)
        eyebrow = QLabel("01  /  MISSION CONTROL")
        eyebrow.setObjectName("Eyebrow")
        hero_layout.addWidget(eyebrow)

        self.status_label = QLabel("READY FOR COMMANDS")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setObjectName("Status")
        self.status_label.setWordWrap(True)
        self.status_label.setProperty("resultState", "ready")
        hero_layout.addWidget(self.status_label)

        status_note = QLabel("Execution status comes from actual tool responses, not AI narration.")
        status_note.setObjectName("Muted")
        status_note.setWordWrap(True)
        hero_layout.addWidget(status_note)

        self.hud = HUDWidget()
        self.hud.setMinimumHeight(170)
        hero_layout.addWidget(self.hud, stretch=1)
        surface.addWidget(hero, stretch=3)

        insights = QFrame()
        insights.setObjectName("InfoPanel")
        insights_layout = QVBoxLayout(insights)
        insights_layout.setContentsMargins(20, 18, 20, 18)
        insights_layout.setSpacing(7)
        meta = QLabel("02  /  TRUST & CONTROL")
        meta.setObjectName("Eyebrow")
        insights_layout.addWidget(meta)

        privacy_header = QLabel("DATA SHARING")
        privacy_header.setObjectName("InfoHeading")
        insights_layout.addWidget(privacy_header)
        privacy_items = (
            ("Cloud speech recognition", config.ALLOW_CLOUD_STT),
            ("Cloud speech output", config.ALLOW_CLOUD_TTS),
            ("Cloud screen", config.ALLOW_CLOUD_VISION),
            ("Cloud clipboard approval", config.ENABLE_CLIPBOARD_MONITOR and config.ALLOW_CLOUD_CLIPBOARD),
            ("Local webcam photos", config.ALLOW_LOCAL_CAMERA),
            ("Local clipboard memory", config.ENABLE_CLIPBOARD_MONITOR and config.REMEMBER_CLIPBOARD),
        )
        self.privacy_label = QLabel(
            "\n".join(f"{name}: {'ON' if enabled else 'OFF'}" for name, enabled in privacy_items)
        )
        self.privacy_label.setObjectName("PrivacySummary")
        self.privacy_label.setWordWrap(True)
        insights_layout.addWidget(self.privacy_label)

        state_heading = QLabel("LAST EXECUTION")
        state_heading.setObjectName("InfoHeading")
        insights_layout.addWidget(state_heading)
        self.execution_label = QLabel("No actions executed in this session.")
        self.execution_label.setTextFormat(Qt.TextFormat.PlainText)
        self.execution_label.setWordWrap(True)
        self.execution_label.setObjectName("ExecutionSummary")
        self.execution_label.setMinimumHeight(60)
        insights_layout.addWidget(self.execution_label)

        self.validation_label = QLabel(
            "Sensitive actions require your approval. A tool report is not independent verification."
        )
        self.validation_label.setObjectName("Muted")
        self.validation_label.setWordWrap(True)
        insights_layout.addWidget(self.validation_label)
        insights_layout.addStretch(1)
        surface.addWidget(insights, stretch=2)
        layout.addLayout(surface, stretch=5)

        activity_heading = QHBoxLayout()
        activity_title = QLabel("03  /  ACTIVITY TIMELINE")
        activity_title.setObjectName("Eyebrow")
        activity_heading.addWidget(activity_title)
        activity_heading.addStretch()
        activity_hint = QLabel("LATEST EVENTS  •  LOCAL DISPLAY")
        activity_hint.setObjectName("Muted")
        activity_heading.addWidget(activity_hint)
        layout.addLayout(activity_heading)

        self.console = QTextEdit()
        self.console.setObjectName("ActivityConsole")
        self.console.setReadOnly(True)
        self.console.setPlaceholderText("Ready to record actual command and execution events…")
        self.console.document().setMaximumBlockCount(500)
        layout.addWidget(self.console, stretch=3)

        composer = QFrame()
        composer.setObjectName("CommandPanel")
        composer_layout = QVBoxLayout(composer)
        composer_layout.setContentsMargins(16, 12, 16, 13)
        composer_layout.setSpacing(9)

        composer_title = QLabel("SEND A COMMAND")
        composer_title.setObjectName("Eyebrow")
        composer_header = QHBoxLayout()
        composer_header.addWidget(composer_title)
        composer_header.addStretch()
        self.voice_label = QLabel("Mic inactive")
        self.voice_label.setTextFormat(Qt.TextFormat.PlainText)
        self.voice_label.setObjectName("InfoHeading")
        composer_header.addWidget(self.voice_label)
        self.change_mic = QPushButton("Change mic")
        self.change_mic.setObjectName("Suggestion")
        self.change_mic.setToolTip("Close this input and choose another. Select Retry mic to start listening again.")
        self.change_mic.hide()
        self.change_mic.clicked.connect(lambda: self._events.emit("voice_change_input"))
        composer_header.addWidget(self.change_mic)
        self.mic_input = QComboBox()
        self.mic_input.setAccessibleName("Microphone input")
        self.mic_input.setFixedWidth(245)
        self.mic_input.hide()
        composer_header.addWidget(self.mic_input)
        self.retry_mic = QPushButton("Retry mic")
        self.retry_mic.setObjectName("Suggestion")
        self.retry_mic.setToolTip("Check your default sound input and allow desktop microphone access, then retry.")
        self.retry_mic.hide()
        self.retry_mic.clicked.connect(lambda: self._events.emit("voice_retry", self.mic_input.currentData()))
        composer_header.addWidget(self.retry_mic)
        composer_layout.addLayout(composer_header)

        input_row = QHBoxLayout()
        input_row.setSpacing(9)
        self.command_input = QLineEdit()
        self.command_input.setObjectName("CommandInput")
        self.command_input.setPlaceholderText("Ask Jarvis to do a specific task…")
        self.command_input.setAccessibleName("Jarvis command")
        self.command_input.returnPressed.connect(self._emit_command)
        input_row.addWidget(self.command_input, stretch=1)

        talk = self.talk_button = QPushButton("TALK")
        talk.setEnabled(False)
        talk.setObjectName("SecondaryAction")
        talk.setToolTip("Listen for one command; requires a local Vosk model")
        talk.clicked.connect(lambda: self._events.emit("jarvis_wake", {"source": "app_internal"}))
        input_row.addWidget(talk)

        execute = QPushButton("RUN TASK")
        execute.setObjectName("PrimaryAction")
        execute.setCursor(Qt.PointingHandCursor)
        execute.clicked.connect(self._emit_command)
        input_row.addWidget(execute)

        stop_btn = QPushButton("STOP")
        stop_btn.setObjectName("StopAction")
        stop_btn.setToolTip("Request interruption and cancel pending approvals")
        stop_btn.clicked.connect(self._request_stop)
        input_row.addWidget(stop_btn)
        composer_layout.addLayout(input_row)

        suggestions = QHBoxLayout()
        suggestions.setSpacing(8)
        tip = QLabel("TRY")
        tip.setObjectName("Muted")
        suggestions.addWidget(tip)
        for prompt in ("system check", "AI status", "open notepad", "list files"):
            button = QPushButton("AI Status" if prompt == "AI status" else prompt.title())
            button.setObjectName("Suggestion")
            button.setToolTip("Fill the command field; do not run automatically")
            button.clicked.connect(
                lambda checked=False, value=prompt: self._prefill_command(value)
            )
            suggestions.addWidget(button)
        convert = QPushButton("Convert file")
        convert.setObjectName("Suggestion")
        convert.clicked.connect(self._choose_conversion)
        suggestions.addWidget(convert)
        suggestions.addStretch()
        composer_layout.addLayout(suggestions)
        layout.addWidget(composer)

        footer = QLabel(
            "JARVIS-X  /  ACTIONS REQUIRE EVIDENCE   •   CLOUD SHARING IS OPT-IN"
        )
        footer.setObjectName("Footer")
        footer.setAlignment(Qt.AlignCenter)
        layout.addWidget(footer)

    @Slot()
    def _toggle_window(self) -> None:
        if self._closed:
            return
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()

    def _choose_conversion(self):
        from core.conversion_catalog import output_choices, conversion_help
        path, _ = QFileDialog.getOpenFileName(self, "Choose a local file to convert")
        if not path:
            return
        choices = [name.upper() for name in output_choices(path)]
        if not choices:
            self._append_log("No available output for that file. " + conversion_help()["message"])
            return
        selected_text = "TXT (selected pages)"
        if path.lower().endswith(".pdf") and "TXT" in choices:
            choices.append(selected_text)
        fmt, accepted = QInputDialog.getItem(self, "Convert file", "Output format", choices, 0, False)
        if accepted:
            # The command is reviewed before submission and the worker asks for consent.
            if any(c in path for c in ('"', '\n', '\r')):
                self._append_log("Rename this file without double quotes or line breaks before converting.")
                return
            if fmt == selected_text:
                from executor.pdf_text_worker import parse_pages
                pages, accepted = QInputDialog.getText(self, "PDF pages", "Page numbers or ranges, e.g. 1,3-5")
                if not accepted:
                    return
                try:
                    parse_pages(pages)
                except ValueError:
                    self._append_log("Invalid PDF selection. Use page numbers from 1 through 300, e.g. 1,3-5.")
                    return
                self._prefill_command(f'Extract pages {pages.strip()} from "{path}" to TXT')
            else:
                self._prefill_command(f'Convert "{path}" to {fmt}')

    def _prefill_command(self, text: str) -> None:
        """Suggestions fill the field; no action occurs without another click."""
        self.command_input.setText(text)
        self.command_input.setFocus()

    @Slot(object)
    def _on_voice_state(self, state):
        notice = state.get("notice")
        try:
            if self._closed or state["revision"] <= self._voice_revision:
                return
            self._voice_revision = state["revision"]
            self.voice_label.setText(state["label"])
            self.talk_button.setEnabled(state["available"])
            retry = state.get("retry", False)
            inputs = state.get("inputs", {})
            self.change_mic.setVisible(state.get("can_change", False))
            self.retry_mic.setVisible(retry)
            self.mic_input.setVisible(retry and bool(inputs))
            if retry:
                self.mic_input.clear()
                self.mic_input.addItem("System default", None)
                for index, (name, host) in inputs.items():
                    self.mic_input.addItem(f"{host} • {name} [{index}]", index)
            if notice and self.voice_label.isVisible() and not self.isMinimized():
                # The worker uses the local transcript if this window is
                # hidden, closed or unable to render before the deadline.
                self.voice_label.repaint()
                notice["displayed"] = True
        finally:
            if notice:
                notice["done"].set()

    def _request_stop(self) -> None:
        """Request cancellation, without falsely promising that external actions stopped."""
        from core.action_policy import get_action_approvals
        self._events.emit("interrupt_autonomy", {"source": "ui"})
        get_action_approvals().cancel_all()
        self._events.emit("interrupt_tts", {"source": "ui"})
        self.status_label.setText("INTERRUPT REQUESTED")
        self.execution_label.setText(
            "Cancellation requested. External actions already running may still finish."
        )
        self._append_log("SYSTEM > Stop requested; pending approvals cancelled.")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() == Qt.LeftButton:
            self.move(event.globalPos() - self._drag_pos)
            event.accept()

    @Slot(dict)
    def _on_action_approval(self, payload: dict) -> None:
        """Show a real local user confirmation, never auto-approve LLM input."""
        if self._closed:
            return
        from core.action_policy import get_action_approvals
        request_id = payload.get("request_id", "")
        action = str(payload.get("action", "unknown"))
        summary = str(payload.get("summary", ""))[:180]
        manager = get_action_approvals()
        if not isinstance(request_id, str) or request_id in self._approval_boxes or not manager.is_pending(request_id):
            return
        if self.isMinimized() or not self.isVisible():
            self.showNormal()
            self.raise_()
            self.activateWindow()

        box = QMessageBox(self)
        box.setWindowTitle("JARVIS — approval required")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setTextFormat(Qt.TextFormat.PlainText)
        input_hint = ""
        if action in {"automation:type", "automation:press_key", "click_element", "get_ui_tree"}:
            input_hint = "After choosing Yes, refocus the indicated window within 5 seconds.\n"
        elif action in {"manage_memory", "manage_reminder", "share_search", "manage_skill"}:
            input_hint = "Open Show Details to review the complete text before approving.\n"
        elif action == "skill:music" and payload.get("details"):
            input_hint = "Check the search and save folder in Show Details before contacting YouTube.\n"
        elif action == "skill:communication":
            input_hint = "Review the recipient and full message in Show Details. A draft shares data with the browser and service.\n"
        elif action == "execute_python":
            input_hint = "Review the complete program in Show Details. It can access files and the network as you.\n"
        elif action == "skill:system_agent":
            input_hint = "Review the request in Show Details. Running the generated code requires separate approval.\n"
        elif action == "trigger_n8n" or action.startswith("mcp:"):
            input_hint = "Open Show Details to review all outgoing data. Treat it as untrusted text.\n"
        elif action == "open_executable":
            input_hint = "This file or shortcut may run code. Check the full path and trust its source before approving.\n"
        elif action == "kill_process":
            input_hint = "This requests closure of all matching processes. Save open work first.\n"
        elif action == "automation:click":
            input_hint = "Yes moves the pointer back and clicks this point. Check the visible control first.\n"
        box.setText(
            f"Jarvis requests permission to perform:\n{action}\n\n"
            f"Target: {summary}\n\n"
            f"{input_hint}Only approve if you intentionally asked for this specific action. "
            "If uncertain, choose No."
        )
        if payload.get("details"):
            box.setDetailedText(payload["details"])
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        self._approval_boxes[request_id] = box

        def finish(result: int) -> None:
            self._approval_boxes.pop(request_id, None)
            manager.respond(request_id, result == QMessageBox.StandardButton.Yes)
            box.deleteLater()

        box.finished.connect(finish)
        box.open()

    @Slot(str)
    def _dismiss_approval(self, request_id: str) -> None:
        box = self._approval_boxes.get(request_id)
        if box is not None:
            box.reject()

    def closeEvent(self, event) -> None:
        self._closed = True
        self.signals.blockSignals(True)
        from core.action_policy import get_action_approvals
        get_action_approvals().set_ui_ready(False)
        for box in list(self._approval_boxes.values()):
            box.reject()
        # The EventBus outlives this widget; never retain a stale Qt Signal.emit.
        if self._events:
            for event_name, callback in self._bus_handlers:
                self._events.unsubscribe(event_name, callback)
        self._bus_handlers.clear()
        self._reminder_timer.stop()
        self.hud._timer.stop()
        self.hud._stats_timer.stop()
        super().closeEvent(event)

    def _emit_command(self) -> None:
        text = self.command_input.text().strip()
        if not text:
            return
        from core.direct_requests import direct_request
        from core.privacy import redact
        direct = direct_request(text)
        private = direct and direct[0] in {"local_memory", "dashboard_reminder", "research_followup"}
        self._append_log("USR > Local request" if private else f"USR > {redact(text)}")
        self.command_input.clear()
        self._events.emit("command_received", {"text": text})
        self.status_label.setText("WAITING FOR TOOL RESULTS")
        self.execution_label.setText("Command submitted; no action result has been confirmed yet.")

    @Slot(dict)
    def _on_command_result(self, payload: dict) -> None:
        """Render the executor's status, not an unverified AI completion claim."""
        if self._closed:
            return
        message = str(payload.get("message") or "No execution result details.")
        status = str(payload.get("status") or "unverified").lower()
        reported_success = payload.get("success") is True
        if payload.get("action") == "local_memory" and reported_success:
            label = "LOCAL MEMORY"
        elif payload.get("action") == "skill_settings" and reported_success:
            label = "SKILL PERMISSIONS"
        elif payload.get("action") == "dashboard_reminder" and reported_success:
            label = "SAVED REMINDERS"
            self._reminder_timer.start(100)
        elif status == "sentence_match" and reported_success:
            label = "WORDING MATCH • CLAIM UNVERIFIED"
        elif status == "related_passages" and reported_success:
            label = "RELATED PASSAGES • REVIEW REQUIRED"
        elif status in {"source_displayed", "research_cleared"} and reported_success:
            label = "LOCAL RESEARCH"
        elif status in {"no_passages", "no_passage_match"}:
            label = "INSUFFICIENT EVIDENCE"
        elif status == "metadata_conflict":
            label = "CONFLICTING PUBLICATION RECORDS"
        elif status in {"research_partial", "doi_partial"}:
            label = "PARTIAL SOURCE RESULTS"
        elif status in {"research_sources", "doi_matched", "sourced_excerpt_retrieval"} and reported_success:
            label = "SOURCES • CLAIMS NOT VERIFIED"
        elif status == "sources_retrieved" and reported_success:
            label = "SEARCH SNIPPETS • FACTS NOT VERIFIED"
        elif status == "weather_estimate" and reported_success:
            label = "OPEN-METEO ESTIMATE"
        elif status in {"model_inventory", "model_selected"} and reported_success:
            label = "LOCAL MODEL SETTINGS"
        elif status == "memory_recalled":
            label = "LOCAL CONVERSATION HISTORY"
        elif status == "notes_found":
            label = "LOCAL NOTE EXCERPTS"
        elif status == "calculated" and reported_success:
            label = "LOCAL CALCULATION"
        elif status == "conversion_options":
            label = "LOCAL CONVERSION OPTIONS"
        elif status == "file_created" and reported_success:
            label = "FILE CREATED"
        elif status == "app_window_observed" and reported_success:
            label = "APP WINDOW OBSERVED"
        elif status == "app_launch_requested" and reported_success:
            label = "APP LAUNCH REQUESTED"
        elif status == "browser_open_requested" and reported_success:
            label = "BROWSER REQUEST SENT"
        elif reported_success:
            label = "EXECUTOR REPORTED SUCCESS"
        elif status == "ai_answer_unverified":
            label = "AI ANSWER • FACTS NOT VERIFIED"
        elif payload.get("action") == "chat" and status == "unverified":
            label = "CHAT RESPONSE • NOT ACTION VERIFIED"
        elif status in ("busy", "interrupt_requested"):
            label = "ACTION WAITING / INTERRUPTED"
        else:
            label = "ATTENTION REQUIRED • NOT COMPLETED"
        self.status_label.setText(label)
        summary = message if len(message) <= 500 else message[:499] + "…"
        detail = summary if status == "browser_open_requested" else f"{status.upper()}: {summary}"
        self.execution_label.setText(detail if len(detail) <= 105 else detail[:102] + "…")
        self._append_log(f"JARVIS [{status.upper()}] > {message}")
        route = payload.get("local_route")
        if status == "ai_answer_unverified" and isinstance(route, dict):
            note = " • reasoning model unavailable, used primary" if route.get("fallback") else ""
            self._append_log(f"LOCAL AI > {route['model']} • {route['tier']}{note}")
        result = payload.get("exec_result") or payload
        show_sources = status in {"source_displayed", "sentence_match", "related_passages",
                                  "sources_retrieved", "research_sources", "research_partial", "doi_matched",
                                  "doi_partial", "sourced_excerpt_retrieval", "page_text_observed", "search_headings_observed"}
        if ((reported_success and show_sources) or status == "metadata_conflict") and isinstance(result, dict):
            output = result.get("output")
            if isinstance(output, str) and output:
                self._append_log(output[:8500])
        self._streaming = False

    def _append_log(self, line: str) -> None:
        """Insert user/tool text literally, never as rich-text HTML."""
        cursor = self.console.textCursor()
        cursor.movePosition(QTextCursor.End)
        if not self.console.document().isEmpty():
            cursor.insertBlock()
        line = str(line)
        cursor.insertText(line if len(line) <= 8000 else line[:7999] + "…")
        self.console.setTextCursor(cursor)
        self.console.ensureCursorVisible()

    @Slot(dict)
    def _on_stream_output(self, payload: dict) -> None:
        if self._closed:
            return
        token = payload.get("token", "")
        reset = payload.get("reset", False)
        if reset or not self._streaming:
            self._append_log("")
            self._streaming = True
        cursor = self.console.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(token)
        self.console.setTextCursor(cursor)

    @Slot(dict)
    def _on_cinematic_log(self, payload: dict) -> None:
        text = payload.get("text", "")
        if self._closed or not isinstance(text, str) or not text:
            return
        if text.startswith("[USER] ") and self.console.document().lastBlock().text() == "USR > " + text[7:]:
            return
        self._append_log(text[:500])

    @Slot(dict)
    def _on_command_progress(self, payload: dict) -> None:
        if self._closed or payload.get("stage") == "done":
            return  # The structured command_result owns the final status.
        text = payload.get("text", "")
        if isinstance(text, str) and text:
            self.status_label.setText("RUNNING / " + text[:56].upper())
            self.execution_label.setText("Progress reported; final task status not yet confirmed.")
            self._append_log(f"[STATUS] {text[:500]}")


class HUDWidget(QWidget):
    """Futuristic circular HUD with neon glow and high-end gradients."""

    def __init__(self) -> None:
        super().__init__()
        self._angle = 0.0
        self._pulse = 0.0
        self._stats = {
            "cpu_percent": 0.0,
            "memory_percent": 0.0,
            "battery_percent": None,
            "active_window": "System"
        }
        
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(30) # Animation Timer
        
        self._stats_timer = QTimer(self)
        self._stats_timer.timeout.connect(self._update_stats)
        self._stats_timer.start(1000) # 1Hz Stats Update

    def _tick(self) -> None:
        # Rotation speed based on CPU Load: Base 1.0 + Scale 0.1 * CPU%
        rotation_speed = 1.0 + (self._stats["cpu_percent"] * 0.1)
        self._angle = (self._angle + rotation_speed) % 360
        self._pulse = (self._pulse + 0.05) % 6.28 # Sin Wave for Pulse
        self.update()

    def _update_stats(self) -> None:
        self._stats = get_system_stats()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        
        center = self.rect().center()
        radius = min(self.width(), self.height()) // 2 - 20
        
        # Base pulsing glow
        import math
        alpha = int(100 + 50 * math.sin(self._pulse))
        accent = QColor(0, 255, 255, alpha)
        
        # Outer Ring
        pen = QPen(accent)
        pen.setWidth(2)
        painter.setPen(pen)
        painter.drawEllipse(center, radius, radius)
        
        # Rotating Arcs
        pen.setWidth(4)
        painter.setPen(pen)
        painter.drawArc(
            center.x() - radius, center.y() - radius, radius * 2, radius * 2,
            int(self._angle * 16), int(60 * 16)
        )
        painter.drawArc(
            center.x() - radius, center.y() - radius, radius * 2, radius * 2,
            int((self._angle + 180) * 16), int(60 * 16)
        )
        
        # Inner Data Rings
        inner_r = int(radius * 0.7)
        pen.setWidth(1)
        pen.setStyle(Qt.DotLine)
        painter.setPen(pen)
        painter.drawEllipse(center, inner_r, inner_r)
        
        # Scanning line
        pen.setStyle(Qt.SolidLine)
        pen.setWidth(2)
        painter.setPen(pen)
        scan_angle = (self._angle * 2) % 360
        px = center.x() + inner_r * math.cos(math.radians(scan_angle))
        py = center.y() + inner_r * math.sin(math.radians(scan_angle))
        painter.drawLine(center.x(), center.y(), int(px), int(py))
        
        # Performance Overlay (Neural Metadata)
        painter.setPen(QColor(0, 255, 255, 180))
        painter.setFont(QFont("Segoe UI Semibold", 8))
        
        # Bottom Left: Window Info
        win_text = (self._stats["active_window"][:25] + "..") if len(self._stats["active_window"]) > 25 else self._stats["active_window"]
        painter.drawText(center.x() - radius, center.y() + radius + 15, f"CTX: {win_text.upper()}")
        
        # Top Right: CPU/RAM
        painter.drawText(center.x() + radius + 16, center.y() - radius - 5, f"CPU: {int(self._stats['cpu_percent'])}%")
        painter.drawText(center.x() + radius + 16, center.y() - radius + 10, f"RAM: {int(self._stats['memory_percent'])}%")
        
        # Bottom Right: Battery
        if self._stats["battery_percent"] is not None:
            painter.drawText(center.x() + radius + 16, center.y() + radius + 15, f"PWR: {int(self._stats['battery_percent'])}%")
