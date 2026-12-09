"""Transceiver Coordinator (:8787) — FastAPI + WebSocket bridge between 90s PWA, Hermes Gateway API, and Speech/Avatar runtime."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .channels import ChannelPreset, ChannelRegistry
from .config import LanguageCode, TransceiverConfig, normalize_language
from .runtime.avatar_runner import AvatarVoiceRunner
from .runtime.speech_backends import SpeechBackendManager
from .tailscale import get_tailscale_status

logger = logging.getLogger("hermes.plugin.transceiver")

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _get_api_server_key() -> str | None:
    """Retrieve API_SERVER_KEY strictly through Hermes's public secret_scope API."""
    try:
        from agent.secret_scope import get_secret

        return get_secret("API_SERVER_KEY")
    except Exception:
        return None


@dataclass
class CoordinatorState:
    """Mutable live state of the Transceiver Coordinator."""

    config: TransceiverConfig
    channels: ChannelRegistry
    speech: SpeechBackendManager
    avatar: AvatarVoiceRunner
    active_channel_number: int = 1
    ptt_mode: bool = False
    is_transmitting: bool = False
    last_tool_event: dict[str, Any] | None = None
    sessions: dict[int, list[dict[str, str]]] = field(default_factory=dict)

    @property
    def active_channel(self) -> ChannelPreset:
        ch = self.channels.get(self.active_channel_number)
        if ch is not None:
            return ch
        all_ch = self.channels.list_channels()
        return all_ch[0]

    def snapshot(self) -> dict[str, Any]:
        ts = get_tailscale_status()
        return {
            "active_channel": self.active_channel.to_dict(),
            "channels": [c.to_dict() for c in self.channels.list_channels()],
            "language": self.speech.active_language,
            "ptt_mode": self.ptt_mode,
            "is_transmitting": self.is_transmitting,
            "speech": self.speech.status(),
            "avatar": self.avatar.status().to_dict(),
            "tailscale": ts.to_dict(),
            "last_tool_event": self.last_tool_event,
        }


class ConnectionHub:
    """Tracks connected WebSocket PWA clients and broadcasts state/audio events."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        message = json.dumps({"type": event_type, "ts": time.time(), "data": payload}, ensure_ascii=False)
        stale: list[WebSocket] = []
        for client in list(self._clients):
            try:
                await client.send_text(message)
            except Exception:
                stale.append(client)
        for client in stale:
            self._clients.discard(client)


async def stream_hermes_completion(
    *,
    api_base_url: str,
    channel: ChannelPreset,
    language: LanguageCode,
    history: list[dict[str, str]],
    user_text: str,
    timeout: float = 45.0,
) -> tuple[str, bool]:
    """Send a channel-scoped turn to Hermes Gateway API (:8642/v1/chat/completions) via SSE.

    Returns (assistant_text, connected_to_gateway).
    """
    lang_directive = (
        "Respond naturally in Korean (한국어) unless the user explicitly speaks another language."
        if language == "ko"
        else "Respond naturally in concise spoken English."
    )
    messages = [
        {"role": "system", "content": f"{channel.system_prompt}\n{lang_directive}"},
        *history[-10:],
        {"role": "user", "content": user_text},
    ]
    headers = {"Content-Type": "application/json"}
    api_key = _get_api_server_key()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    url = f"{api_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": "hermes-agent",
        "messages": messages,
        "stream": True,
        "user": f"transceiver-ch{channel.number}-{channel.slug}",
    }

    chunks: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", url, json=payload, headers=headers) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="replace")[:200]
                    raise RuntimeError(f"Gateway HTTP {resp.status_code}: {body}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        event = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    delta = (event.get("choices") or [{}])[0].get("delta") or {}
                    piece = delta.get("content")
                    if piece:
                        chunks.append(piece)
        reply = "".join(chunks).strip()
        if reply:
            return reply, True
    except Exception as exc:
        logger.debug("Hermes Gateway API unavailable at %s: %s", url, exc)

    # Graceful local radio response when Hermes Gateway API isn't started yet
    if language == "ko":
        fallback = (
            f"[{channel.callsign}] 수신 완료: \"{user_text}\". "
            "현재 Hermes Gateway API(:8642)가 오프라인이라 로컬 대기 모드로 응답했습니다."
        )
    else:
        fallback = (
            f"[{channel.callsign}] Copy that: \"{user_text}\". "
            "Hermes Gateway API (:8642) is currently offline, replying in local standby mode."
        )
    return fallback, False


def create_coordinator_app(
    config: TransceiverConfig | None = None,
    *,
    channels: ChannelRegistry | None = None,
    speech: SpeechBackendManager | None = None,
    avatar: AvatarVoiceRunner | None = None,
) -> FastAPI:
    """Build the FastAPI application for the Transceiver Coordinator (:8787)."""
    cfg = config or TransceiverConfig()
    channel_reg = channels or ChannelRegistry(default_language=cfg.language)
    speech_mgr = speech or SpeechBackendManager(
        default_language=cfg.language,
        preload_both=cfg.preload_both_languages,
    )
    avatar_runner = avatar or AvatarVoiceRunner(webrtc_port=cfg.webrtc_port)

    state = CoordinatorState(
        config=cfg,
        channels=channel_reg,
        speech=speech_mgr,
        avatar=avatar_runner,
    )
    hub = ConnectionHub()

    app = FastAPI(title="Hermes Transceiver Coordinator", version="0.1.0")
    app.state.transceiver = state
    app.state.hub = hub

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "hermes-transceiver",
            "language": state.speech.active_language,
            "channel": state.active_channel.number,
        }

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        return state.snapshot()

    @app.get("/api/ice-candidates")
    async def get_ice_candidates() -> dict[str, Any]:
        ts = get_tailscale_status()
        return {
            "webrtc_port": state.config.webrtc_port,
            "ice_host_candidates": ts.ice_host_candidates(),
            "tailscale_ipv4": ts.ipv4,
            "tailscale_https_url": ts.https_url,
            "lan_ips": ts.lan_ips,
        }

    @app.post("/api/channel")
    async def switch_channel(body: dict[str, Any]) -> dict[str, Any]:
        target = body.get("channel")
        if target is None:
            raise HTTPException(status_code=400, detail="Missing 'channel' field")
        preset = state.channels.get(target)
        if preset is None:
            raise HTTPException(status_code=404, detail=f"Unknown channel: {target}")
        state.active_channel_number = preset.number
        state.avatar.swap_avatar(preset.avatar_asset)
        await hub.broadcast("channel_changed", {"channel": preset.to_dict()})
        return {"ok": True, "channel": preset.to_dict()}

    @app.post("/api/language")
    async def switch_language(body: dict[str, Any]) -> dict[str, Any]:
        lang_raw = body.get("language")
        if not isinstance(lang_raw, str):
            raise HTTPException(status_code=400, detail="Missing 'language' field")
        lang = state.speech.set_language(lang_raw)
        await hub.broadcast("language_changed", {"language": lang})
        return {"ok": True, "language": lang, "speech": state.speech.status()}

    @app.post("/api/tts")
    async def tts_endpoint(body: dict[str, Any]) -> Response:
        text = str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Missing 'text' field")
        lang_raw = body.get("language")
        lang = normalize_language(lang_raw, fallback=state.speech.active_language) if lang_raw else None
        voice_id = str(body.get("voice_id") or state.active_channel.voice_id)
        result = await asyncio.to_thread(state.speech.synthesize, text, lang, voice_id)
        return Response(
            content=result.wav_bytes,
            media_type="audio/wav",
            headers={
                "X-Transceiver-Backend": result.backend_name,
                "X-Transceiver-Latency-Ms": f"{result.latency_ms:.1f}",
            },
        )

    @app.post("/api/chat")
    async def chat_endpoint(body: dict[str, Any]) -> dict[str, Any]:
        text = str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Missing 'text' field")
        lang_raw = body.get("language")
        lang: LanguageCode = (
            normalize_language(lang_raw, fallback=state.speech.active_language)
            if lang_raw
            else state.speech.active_language
        )
        channel = state.active_channel
        history = state.sessions.setdefault(channel.number, [])

        await hub.broadcast("transcript", {"role": "user", "text": text, "channel": channel.number, "language": lang})
        reply, gateway_connected = await stream_hermes_completion(
            api_base_url=state.config.api_base_url,
            channel=channel,
            language=lang,
            history=history,
            user_text=text,
        )
        history.append({"role": "user", "content": text})
        history.append({"role": "assistant", "content": reply})

        tts_res = await asyncio.to_thread(state.speech.synthesize, reply, lang, channel.voice_id)
        audio_b64 = base64.b64encode(tts_res.wav_bytes).decode("ascii")
        payload = {
            "ok": True,
            "channel": channel.number,
            "language": lang,
            "user_text": text,
            "reply": reply,
            "gateway_connected": gateway_connected,
            "audio_wav_b64": audio_b64,
            "tts_latency_ms": round(tts_res.latency_ms, 1),
            "tts_backend": tts_res.backend_name,
        }
        await hub.broadcast("assistant_reply", payload)
        return payload

    @app.post("/api/stt")
    async def stt_endpoint(
        audio: UploadFile = File(...),
        language: str | None = Form(default=None),
        auto_reply: bool = Form(default=True),
    ) -> dict[str, Any]:
        raw_bytes = await audio.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Empty audio payload")
        lang: LanguageCode = (
            normalize_language(language, fallback=state.speech.active_language)
            if language
            else state.speech.active_language
        )
        stt_res = await asyncio.to_thread(
            state.speech.transcribe,
            raw_bytes,
            lang,
            audio.content_type or "audio/wav",
        )
        result: dict[str, Any] = {
            "ok": True,
            "text": stt_res.text,
            "language": lang,
            "stt_latency_ms": round(stt_res.latency_ms, 1),
            "stt_backend": stt_res.backend_name,
        }
        if auto_reply and stt_res.text:
            chat_res = await chat_endpoint({"text": stt_res.text, "language": lang})
            result["chat"] = chat_res
        return result

    @app.post("/api/internal/tool-event")
    async def internal_tool_event(request: Request, body: dict[str, Any]) -> JSONResponse:
        client_host = request.client.host if request.client else ""
        if client_host not in ("127.0.0.1", "::1", "localhost", "testclient"):
            raise HTTPException(status_code=403, detail="Loopback only")

        phase = str(body.get("phase") or "")
        tool_name = str(body.get("tool_name") or "")
        lang = state.speech.active_language
        event_data: dict[str, Any] = {
            "phase": phase,
            "tool_name": tool_name,
            "task_id": body.get("task_id", ""),
            "language": lang,
        }

        if phase == "pre_tool_call":
            ack_phrase = state.speech.next_tool_ack_phrase(lang)
            tts_res = await asyncio.to_thread(
                state.speech.synthesize, ack_phrase, lang, state.active_channel.voice_id
            )
            event_data["ack_text"] = ack_phrase
            event_data["audio_wav_b64"] = base64.b64encode(tts_res.wav_bytes).decode("ascii")
            event_data["tts_latency_ms"] = round(tts_res.latency_ms, 1)

        state.last_tool_event = {k: v for k, v in event_data.items() if k != "audio_wav_b64"}
        await hub.broadcast("tool_event", event_data)
        return JSONResponse({"ok": True, "phase": phase, "tool_name": tool_name})

    @app.websocket("/ws/transceiver")
    async def ws_transceiver(ws: WebSocket) -> None:
        await hub.connect(ws)
        try:
            await ws.send_text(json.dumps({"type": "state", "ts": time.time(), "data": state.snapshot()}))
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                msg_type = msg.get("type")
                if msg_type == "set_channel" and "channel" in msg:
                    preset = state.channels.get(msg["channel"])
                    if preset:
                        state.active_channel_number = preset.number
                        state.avatar.swap_avatar(preset.avatar_asset)
                        await hub.broadcast("channel_changed", {"channel": preset.to_dict()})
                elif msg_type == "set_language" and "language" in msg:
                    lang = state.speech.set_language(str(msg["language"]))
                    await hub.broadcast("language_changed", {"language": lang})
                elif msg_type == "set_ptt":
                    state.ptt_mode = bool(msg.get("enabled"))
                    await hub.broadcast("ptt_changed", {"ptt_mode": state.ptt_mode})
                elif msg_type == "ping":
                    await ws.send_text(json.dumps({"type": "pong", "ts": time.time()}))
        except WebSocketDisconnect:
            hub.disconnect(ws)

    # Static 90s Transceiver PWA (built assets committed in transceiver/static/)
    if STATIC_DIR.is_dir():
        assets_dir = STATIC_DIR / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/manifest.webmanifest")
        async def manifest_file() -> FileResponse:
            return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")

        @app.get("/sw.js")
        async def sw_file() -> FileResponse:
            return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")

        @app.get("/")
        async def index_page() -> FileResponse:
            index_path = STATIC_DIR / "index.html"
            if not index_path.is_file():
                raise HTTPException(status_code=404, detail="PWA static bundle not built yet.")
            return FileResponse(index_path)

    return app
