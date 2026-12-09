"""Hermes agent tools: `transceiver_switch_channel` and `transceiver_music_control` (YouTube Music)."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .channels import ChannelRegistry
from .config import normalize_language

SWITCH_CHANNEL_SCHEMA: dict[str, Any] = {
    "name": "transceiver_switch_channel",
    "description": (
        "Switch the active 90s transceiver radio channel (1=Nous Girl, 2=Ops Desk, 3=NTV Music) "
        "and/or voice language ('ko' or 'en')."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "channel": {
                "type": "string",
                "description": "Target channel number ('1', '2', '3') or slug ('nous-girl', 'ops', 'ntv').",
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

MUSIC_CONTROL_SCHEMA: dict[str, Any] = {
    "name": "transceiver_music_control",
    "description": (
        "Control YouTube Music in the user's browser on macOS (CH 3 NTV Radio). "
        "Supports play, pause, toggle, next, previous, status, volume_up, volume_down, mute, and search_play."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "play",
                    "pause",
                    "toggle",
                    "next",
                    "previous",
                    "status",
                    "volume_up",
                    "volume_down",
                    "mute",
                    "search_play",
                ],
                "description": "Playback action to send to YouTube Music.",
            },
            "query": {
                "type": "string",
                "description": "Track, artist, or mood query when action is 'search_play'.",
            },
            "browser": {
                "type": "string",
                "enum": ["auto", "Google Chrome", "Arc", "Brave Browser", "Microsoft Edge", "Safari"],
                "description": "Browser hosting the YouTube Music tab (default: auto-detect).",
            },
        },
        "required": ["action"],
    },
}

CHROMIUM_BROWSERS: tuple[str, ...] = (
    "Google Chrome",
    "Arc",
    "Brave Browser",
    "Microsoft Edge",
)

# Pure DOM script executed inside the active YouTube Music tab (music.youtube.com).
YTM_ACTION_JS: dict[str, str] = {
    "toggle": (
        "(function(){var b=document.querySelector('#play-pause-button');"
        "if(b){b.click();return 'toggled';}"
        "var v=document.querySelector('video');if(v){if(v.paused)v.play();else v.pause();return 'toggled-video';}"
        "return 'no-player';})()"
    ),
    "play": (
        "(function(){var v=document.querySelector('video');"
        "if(v){if(v.paused)v.play();return 'playing';}"
        "var b=document.querySelector('#play-pause-button');"
        "if(b){b.click();return 'clicked-play';}return 'no-player';})()"
    ),
    "pause": (
        "(function(){var v=document.querySelector('video');"
        "if(v){if(!v.paused)v.pause();return 'paused';}"
        "var b=document.querySelector('#play-pause-button');"
        "if(b){b.click();return 'clicked-pause';}return 'no-player';})()"
    ),
    "next": (
        "(function(){var b=document.querySelector('.next-button');"
        "if(b){b.click();return 'next';}return 'no-next-button';})()"
    ),
    "previous": (
        "(function(){var b=document.querySelector('.previous-button');"
        "if(b){b.click();return 'previous';}return 'no-previous-button';})()"
    ),
    "volume_up": (
        "(function(){var v=document.querySelector('video');"
        "if(v){v.volume=Math.min(1,v.volume+0.15);return 'volume:'+Math.round(v.volume*100);}"
        "return 'no-video';})()"
    ),
    "volume_down": (
        "(function(){var v=document.querySelector('video');"
        "if(v){v.volume=Math.max(0,v.volume-0.15);return 'volume:'+Math.round(v.volume*100);}"
        "return 'no-video';})()"
    ),
    "mute": (
        "(function(){var v=document.querySelector('video');"
        "if(v){v.muted=!v.muted;return v.muted?'muted':'unmuted';}return 'no-video';})()"
    ),
    "status": (
        "(function(){var t=document.querySelector('.title.ytmusic-player-bar');"
        "var a=document.querySelector('.byline.ytmusic-player-bar');"
        "var v=document.querySelector('video');"
        "var state=v?(v.paused?'paused':'playing'):'unknown';"
        "return JSON.stringify({title:t?t.textContent.trim():'',artist:a?a.textContent.trim():'',state:state});})()"
    ),
}


def _escape_applescript_str(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _build_chromium_applescript(browser_name: str, js_code: str) -> str:
    escaped_js = _escape_applescript_str(js_code)
    escaped_browser = _escape_applescript_str(browser_name)
    return (
        f'tell application "{escaped_browser}"\n'
        "  if not running then return \"NOT_RUNNING\"\n"
        "  repeat with w in windows\n"
        "    repeat with t in tabs of w\n"
        '      if (URL of t as text) contains "music.youtube.com" then\n'
        f'        return execute t javascript "{escaped_js}"\n'
        "      end if\n"
        "    end repeat\n"
        "  end repeat\n"
        '  return "NO_YTM_TAB"\n'
        "end tell"
    )


def _build_safari_applescript(js_code: str) -> str:
    escaped_js = _escape_applescript_str(js_code)
    return (
        'tell application "Safari"\n'
        "  if not running then return \"NOT_RUNNING\"\n"
        "  repeat with w in windows\n"
        "    repeat with t in tabs of w\n"
        '      if (URL of t as text) contains "music.youtube.com" then\n'
        f'        return do JavaScript "{escaped_js}" in t\n'
        "      end if\n"
        "    end repeat\n"
        "  end repeat\n"
        '  return "NO_YTM_TAB"\n'
        "end tell"
    )


def _run_osascript(script: str, timeout: float = 5.0) -> tuple[bool, str]:
    osascript = shutil.which("osascript")
    if not osascript:
        return False, "osascript is not available on this OS."
    try:
        proc = subprocess.run(
            [osascript, "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "AppleScript error").strip()
    return True, (proc.stdout or "").strip()


def control_youtube_music(
    action: str,
    query: str = "",
    browser: str = "auto",
    runner: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Execute a YouTube Music control action via macOS browser automation."""
    action = str(action or "").strip().lower()
    if action not in YTM_ACTION_JS and action != "search_play":
        return {"ok": False, "error": f"Unsupported music action: {action}"}

    if action == "search_play":
        cleaned_query = str(query or "").strip()
        if not cleaned_query:
            return {"ok": False, "error": "Provide a non-empty `query` for search_play."}
        url = f"https://music.youtube.com/search?q={urllib.parse.quote_plus(cleaned_query)}"
        if runner is not None:
            ok, out = runner(f'open location "{_escape_applescript_str(url)}"')
            return {"ok": ok, "action": action, "query": cleaned_query, "url": url, "detail": out}
        open_bin = shutil.which("open")
        if not open_bin:
            return {"ok": False, "error": "`open` command unavailable on this platform.", "url": url}
        try:
            proc = subprocess.run([open_bin, url], capture_output=True, text=True, timeout=5.0, check=False)
            return {
                "ok": proc.returncode == 0,
                "action": action,
                "query": cleaned_query,
                "url": url,
                "detail": "Opened YouTube Music search in default browser.",
            }
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "error": str(exc), "url": url}

    if runner is None and platform.system() != "Darwin":
        return {
            "ok": False,
            "action": action,
            "error": "YouTube Music browser control currently supports macOS (osascript).",
        }

    exec_fn = runner or _run_osascript
    js_code = YTM_ACTION_JS[action]
    browsers_to_try = list(CHROMIUM_BROWSERS) + ["Safari"] if browser == "auto" else [browser]

    last_error = "No running browser tab found with music.youtube.com open."
    for candidate in browsers_to_try:
        script = (
            _build_safari_applescript(js_code)
            if candidate == "Safari"
            else _build_chromium_applescript(candidate, js_code)
        )
        ok, output = exec_fn(script)
        if not ok:
            last_error = f"{candidate}: {output}"
            continue
        if output in ("NOT_RUNNING", "NO_YTM_TAB", ""):
            continue
        result: dict[str, Any] = {
            "ok": True,
            "action": action,
            "browser": candidate,
            "result": output,
        }
        if action == "status":
            try:
                result["now_playing"] = json.loads(output)
            except json.JSONDecodeError:
                pass
        return result

    return {
        "ok": False,
        "action": action,
        "error": last_error,
        "hint": (
            "Open https://music.youtube.com in Chrome, Arc, Brave, Edge, or Safari. "
            "For Chromium browsers, enable 'View > Developer > Allow JavaScript from Apple Events'."
        ),
    }


def make_switch_channel_handler(
    get_coordinator_url: Callable[[], str],
    registry: ChannelRegistry | None = None,
) -> Callable[[dict[str, Any], Any], str]:
    """Create the Hermes tool handler for `transceiver_switch_channel`."""
    reg = registry or ChannelRegistry()

    def handle_switch_channel(args: dict[str, Any], **kwargs: Any) -> str:
        channel_arg = args.get("channel")
        language_arg = args.get("language")
        response: dict[str, Any] = {"ok": True}

        target_channel = None
        if channel_arg is not None and str(channel_arg).strip():
            target_channel = reg.get(str(channel_arg))
            if target_channel is None:
                return json.dumps(
                    {
                        "ok": False,
                        "error": f"Unknown channel {channel_arg!r}. Available: 1 (nous-girl), 2 (ops), 3 (ntv).",
                    },
                    ensure_ascii=False,
                )
            response["channel"] = target_channel.to_dict()

        target_language = None
        if language_arg is not None and str(language_arg).strip():
            target_language = normalize_language(str(language_arg))
            response["language"] = target_language

        # Best-effort notify local Coordinator if it is currently running
        base_url = get_coordinator_url().rstrip("/")
        coordinator_synced = False
        try:
            if target_channel is not None:
                req = urllib.request.Request(
                    f"{base_url}/api/channel",
                    data=json.dumps({"channel": target_channel.number}).encode("utf-8"),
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

    return handle_switch_channel


def make_music_control_handler() -> Callable[[dict[str, Any], Any], str]:
    """Create the Hermes tool handler for `transceiver_music_control`."""

    def handle_music_control(args: dict[str, Any], **kwargs: Any) -> str:
        result = control_youtube_music(
            action=str(args.get("action") or "status"),
            query=str(args.get("query") or ""),
            browser=str(args.get("browser") or "auto"),
        )
        return json.dumps(result, ensure_ascii=False)

    return handle_music_control
