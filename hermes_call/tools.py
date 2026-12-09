"""Hermes agent tool: `call_switch_contact`."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable

from .config import normalize_language
from .contacts import ContactRegistry

SWITCH_CONTACT_SCHEMA: dict[str, Any] = {
    "name": "call_switch_contact",
    "description": (
        "Switch the active mobile voice call contact ('aria', 'dev' or 1/2) "
        "and/or voice language ('ko' or 'en')."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "contact": {
                "type": "string",
                "description": "Target contact id ('aria', 'dev') or 1-based index ('1', '2').",
            },
            "language": {
                "type": "string",
                "enum": ["ko", "en"],
                "description": "Optional voice language override ('ko' or 'en').",
            },
        },
        "required": [],
    },
}


def make_switch_contact_handler(
    get_coordinator_url: Callable[[], str],
    registry: ContactRegistry | None = None,
) -> Callable[[dict[str, Any], Any], str]:
    """Create the Hermes tool handler for `call_switch_contact`."""
    reg = registry or ContactRegistry()

    def handle_switch_contact(args: dict[str, Any], **kwargs: Any) -> str:
        contact_arg = args.get("contact")
        language_arg = args.get("language")
        response: dict[str, Any] = {"ok": True}

        target_contact = None
        if contact_arg is not None and str(contact_arg).strip():
            target_contact = reg.get(str(contact_arg))
            if target_contact is None:
                return json.dumps(
                    {
                        "ok": False,
                        "error": f"Unknown contact {contact_arg!r}. Available: aria, dev.",
                    },
                    ensure_ascii=False,
                )
            response["contact"] = target_contact.to_dict()

        target_language = None
        if language_arg is not None and str(language_arg).strip():
            target_language = normalize_language(str(language_arg))
            response["language"] = target_language

        base_url = get_coordinator_url().rstrip("/")
        coordinator_synced = False
        try:
            if target_contact is not None:
                req = urllib.request.Request(
                    f"{base_url}/api/contact",
                    data=json.dumps({"contact": target_contact.id}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=1.0):
                    coordinator_synced = True
            if target_language is not None:
                req = urllib.request.Request(
                    f"{base_url}/api/language",
                    data=json.dumps({"language": target_language}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=1.0):
                    coordinator_synced = True
        except (urllib.error.URLError, OSError, TimeoutError):
            coordinator_synced = False

        response["coordinator_synced"] = coordinator_synced
        return json.dumps(response, ensure_ascii=False)

    return handle_switch_contact
