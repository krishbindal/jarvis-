"""Consent-gated communication skill with truthful delivery states.

Resolve the recipient and confirm the complete body before contacting any service.
SMTP acceptance is reported as acceptance, not proof of inbox delivery.
WhatsApp links only prefill a draft; Jarvis never silently presses Send.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Dict
from urllib.parse import quote
import webbrowser

import config
from core.action_policy import ApprovalPreview, check_action
from core.command_control import command_cancelled, cancelled_result
from core.command_patterns import MESSAGE_PATTERNS, message_request
from utils.logger import get_logger

logger = get_logger(__name__)

from core.skill_policy import skill_entry

SKILL_NAME = "communication"
SKILL_DESCRIPTION = "Submit email via SMTP or open a WhatsApp draft for user review."
SKILL_PATTERNS = MESSAGE_PATTERNS

_ROOT = Path(__file__).resolve().parents[1]
_MAX_MESSAGE_CHARS = 10000


def _resolve_contact(identifier: str) -> str | None:
    """Resolve an explicit international number or locally saved contact."""
    name = identifier.strip()
    if name.startswith("+") and name[1:].isdigit():
        return name
    if name.isdigit():
        return name
    matches = set()
    for path in (_ROOT / "data" / "contacts.json", _ROOT / "memory" / "contacts_cache.json"):
        try:
            if not path.is_file():
                continue
            with path.open("r", encoding="utf-8") as source:
                contacts = json.load(source)
            if isinstance(contacts, dict):
                for key, value in contacts.items():
                    if isinstance(key, str) and key.casefold() == name.casefold() and isinstance(value, str):
                        matches.add(value.strip())
        except (OSError, ValueError, TypeError):
            logger.warning("[COMMUNICATION] Could not read local contacts file %s", path.name)
    return matches.pop() if len(matches) == 1 else None


def _review(channel: str, recipient: str, body: str, **fields):
    details = json.dumps({**fields, "Recipient": recipient, "Message": body}, indent=2, ensure_ascii=True)
    preview = ApprovalPreview(f"{channel} to {recipient}", details)
    return check_action("skill:communication", preview)


def _smtp_submit(to_email: str, body: str) -> Dict[str, Any]:
    """Attempt SMTP submission synchronously in the existing command worker."""
    user = config.EMAIL_USER
    password = config.EMAIL_PASS
    if not user or not password or "your-email" in user or "your-app-password" in password:
        return {
            "success": False,
            "status": "config_required",
            "message": "Email credentials are not configured; nothing was sent.",
        }

    host, port = config.SMTP_SERVER, config.SMTP_PORT
    if (not re.fullmatch(r"[A-Za-z0-9.+_-]+@[A-Za-z0-9.-]+\.[A-Za-z]+", to_email)
            or len(to_email) > 254 or ".." in to_email):
        return {"success": False, "status": "invalid_recipient", "message": "Supply a single email address."}
    message = EmailMessage()
    message["From"] = user
    message["To"] = to_email
    message["Subject"] = "Message from JARVIS-X"
    message.set_content(body)

    denied = _review("Submit email", to_email, body, Sender=user, Server=f"{host}:{port}", Subject=str(message["Subject"]))
    if denied is not None:
        return denied

    try:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.starttls(context=ssl.create_default_context())
            if command_cancelled():
                return cancelled_result()
            server.login(user, password)
            if command_cancelled():
                return cancelled_result()
            rejected = server.send_message(message, from_addr=user, to_addrs=[to_email])
        if rejected:
            return {
                "success": False,
                "status": "smtp_rejected",
                "message": "The SMTP server refused at least one recipient. Delivery was not confirmed.",
            }
        return {
            "success": True,
            "status": "smtp_accepted",
            "message": (
                "SMTP server accepted the message. "
                "Inbox delivery and reading have not been verified."
            ),
        }
    except (smtplib.SMTPException, OSError, TimeoutError) as exc:
        logger.warning("[COMMUNICATION] SMTP submission failed (%s)", type(exc).__name__)
        return {
            "success": False,
            "status": "smtp_failed",
            "message": "SMTP submission failed. No successful delivery was confirmed.",
        }


def _whatsapp_draft(recipient: str, body: str) -> Dict[str, Any]:
    phone = _resolve_contact(recipient)
    digits = phone[1:] if isinstance(phone, str) and phone.startswith("+") else ""
    if not re.fullmatch(r"[1-9][0-9]{7,14}", digits):
        return {
            "success": False,
            "status": "recipient_unresolved",
            "message": (
                "I cannot verify the recipient's international phone number. "
                "Use + followed by the country code and phone number, or a saved contact."
            ),
        }
    denied = _review("Open WhatsApp draft", "+" + digits, body, Service="wa.me")
    if denied is not None:
        return denied
    url = f"https://wa.me/{digits}?text={quote(body, safe='')}"
    try:
        opened = webbrowser.open(url)
    except (OSError, ValueError) as exc:
        logger.warning("[COMMUNICATION] Failed to open draft (%s)", type(exc).__name__)
        opened = False
    if not opened:
        return {
            "success": False,
            "status": "draft_not_opened",
            "message": "Could not open a WhatsApp draft. No message was sent.",
        }
    return {
        "success": False,
        "status": "awaiting_manual_send",
        "message": "Requested a WhatsApp draft. Review the recipient and press Send yourself; delivery is not confirmed.",
    }


@skill_entry(SKILL_NAME)
def execute(target: str, extra: Dict[str, Any] = None) -> Dict[str, Any]:
    """Parse an explicit recipient and refuse ambiguous or unverified delivery."""
    if not isinstance(target, str):
        return {"success": False, "status": "invalid_request", "message": "A text instruction is required."}

    request = message_request(target)
    if request:
        channel, recipient, body = request
        if (not body or len(body) > _MAX_MESSAGE_CHARS
                or any(not c.isprintable() and c not in "\r\n\t" for c in body)):
            return {"success": False, "status": "invalid_message",
                    "message": "Use 1–10000 characters of plain text without hidden controls."}
        if channel == "email":
            return _smtp_submit(recipient, body)
        return _whatsapp_draft(recipient, body)

    return {
        "success": False,
        "status": "unrecognized",
        "message": "I couldn't verify a recipient and message. Nothing was sent.",
    }
