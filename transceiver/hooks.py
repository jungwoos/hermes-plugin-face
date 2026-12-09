"""Hermes lifecycle hooks (`pre_tool_call`, `post_tool_call`) for instant tool-wait speech acks."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any, Callable

# Tools that are internal transceiver UI actions and shouldn't speak a "Let me check" preamble.
SILENT_TOOLS = frozenset({"transceiver_switch_channel"})


def _post_tool_event_async(
    coordinator_url: str,
    payload: dict[str, Any],
    timeout: float = 0.15,
) -> None:
    """Fire-and-forget loopback POST so pre_tool_call never blocks Hermes tool execution."""

    def _send() -> None:
        url = f"{coordinator_url.rstrip('/')}/api/internal/tool-event"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout):
                pass
        except (urllib.error.URLError, OSError, TimeoutError):
            # Coordinator not running or busy; stay silent and never disrupt Hermes.
            pass

    thread = threading.Thread(target=_send, name="transceiver-hook-notify", daemon=True)
    thread.start()


def make_pre_tool_call_hook(
    get_coordinator_url: Callable[[], str],
    notifier: Callable[[str, dict[str, Any]], None] | None = None,
) -> Callable[..., None]:
    """Create the `pre_tool_call` callback registered via `ctx.register_hook`.

    Returns `None` immediately so tool execution proceeds without delay.
    """
    send_fn = notifier or _post_tool_event_async

    def on_pre_tool_call(
        tool_name: str = "",
        args: dict[str, Any] | None = None,
        task_id: str = "",
        **kwargs: Any,
    ) -> None:
        if not tool_name or tool_name in SILENT_TOOLS:
            return None
        payload = {
            "phase": "pre_tool_call",
            "tool_name": tool_name,
            "task_id": task_id,
            "arg_keys": sorted(args.keys()) if isinstance(args, dict) else [],
        }
        send_fn(get_coordinator_url(), payload)
        return None

    return on_pre_tool_call


def make_post_tool_call_hook(
    get_coordinator_url: Callable[[], str],
    notifier: Callable[[str, dict[str, Any]], None] | None = None,
) -> Callable[..., None]:
    """Create the `post_tool_call` callback registered via `ctx.register_hook`."""
    send_fn = notifier or _post_tool_event_async

    def on_post_tool_call(
        tool_name: str = "",
        args: dict[str, Any] | None = None,
        result: Any = None,
        task_id: str = "",
        **kwargs: Any,
    ) -> None:
        if not tool_name:
            return None
        payload = {
            "phase": "post_tool_call",
            "tool_name": tool_name,
            "task_id": task_id,
            "ok": not isinstance(result, Exception),
        }
        send_fn(get_coordinator_url(), payload)
        return None

    return on_post_tool_call
