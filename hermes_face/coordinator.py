"""Hermes Call Coordinator (:8788) — Full-duplex streaming voice + avatar bridge."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .config import FaceConfig, LanguageCode, normalize_language
from .contacts import ContactPreset, ContactRegistry
from .runtime.avatar_runner import AvatarVoiceRunner
from .runtime.speech_backends import SpeechBackendManager
from .tailscale import get_tailscale_status

logger = logging.getLogger("hermes.plugin.face")

STATIC_DIR = Path(__file__).resolve().parent / "static"
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？\n])\s*")


def _get_api_server_key() -> str | None:
    """Retrieve API_SERVER_KEY strictly through Hermes's public secret_scope API."""
    try:
        from agent.secret_scope import get_secret

        return get_secret("API_SERVER_KEY")
    except Exception:
        return None


@dataclass
class FaceState:
    """Mutable live state of the Hermes Face Coordinator."""

    config: FaceConfig
    contacts: ContactRegistry
    speech: SpeechBackendManager
    avatar: AvatarVoiceRunner
    active_contact_id: str = "aria"
    muted: bool = False
    call_started_at: float = field(default_factory=time.time)
    active_turn_id: int = 0
    last_tool_event: dict[str, Any] | None = None
    sessions: dict[str, list[dict[str, str]]] = field(default_factory=dict)

    @property
    def active_contact(self) -> ContactPreset:
        c = self.contacts.get(self.active_contact_id)
        if c is not None:
            return c
        return self.contacts.list_contacts()[0]

    def next_turn_id(self) -> int:
        self.active_turn_id += 1
        return self.active_turn_id

    def snapshot(self) -> dict[str, Any]:
        ts = get_tailscale_status()
        return {
            "active_contact": self.active_contact.to_dict(),
            "contacts": [c.to_dict() for c in self.contacts.list_contacts()],
            "language": self.speech.active_language,
            "muted": self.muted,
            "call_started_at": self.call_started_at,
            "active_turn_id": self.active_turn_id,
            "speech": self.speech.status(),
            "avatar": self.avatar.status().to_dict(),
            "tailscale": ts.to_dict(),
            "last_tool_event": self.last_tool_event,
        }


class ConnectionHub:
    """Tracks connected WebSocket PWA/Desktop clients and broadcasts call state & audio events."""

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


def _pop_complete_sentences(buffer: str, first_chunk: bool) -> tuple[list[str], str]:
    """Extract ready-to-speak sentences from a streaming token buffer."""
    parts = SENTENCE_SPLIT_RE.split(buffer)
    if len(parts) > 1:
        ready = [p.strip() for p in parts[:-1] if p.strip()]
        return ready, parts[-1]
    # For the very first chunk, also split on a natural comma pause once long enough for ultra-low TTFA
    if first_chunk and len(buffer) >= 34:
        for sep in (", ", "，", " - ", ": "):
            idx = buffer.find(sep)
            if idx >= 14:
                return [buffer[: idx + len(sep)].strip()], buffer[idx + len(sep) :]
    return [], buffer


async def stream_hermes_sentences(
    *,
    api_base_url: str,
    contact: ContactPreset,
    language: LanguageCode,
    history: list[dict[str, str]],
    user_text: str,
    is_cancelled: Any,
    timeout: float = 45.0,
) -> AsyncIterator[tuple[str, bool]]:
    """Yield `(sentence, gateway_connected)` incrementally as Hermes Gateway SSE tokens arrive."""
    lang_directive = (
        "Respond naturally in short spoken Korean (한국어) sentences suitable for a live phone call."
        if language == "ko"
        else "Respond naturally in short spoken English sentences suitable for a live phone call."
    )
    messages = [
        {"role": "system", "content": f"{contact.system_prompt}\n{lang_directive}"},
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
        "user": f"hermes-face-{contact.id}",
    }

    buf = ""
    yielded_any = False
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", url, json=payload, headers=headers) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="replace")[:200]
                    raise RuntimeError(f"Gateway HTTP {resp.status_code}: {body}")
                async for line in resp.aiter_lines():
                    if is_cancelled():
                        return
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
                    if not piece:
                        continue
                    buf += piece
                    ready, buf = _pop_complete_sentences(buf, first_chunk=not yielded_any)
                    for sentence in ready:
                        yielded_any = True
                        yield sentence, True
        if buf.strip() and not is_cancelled():
            yielded_any = True
            yield buf.strip(), True
        if yielded_any:
            return
    except Exception as exc:
        logger.debug("Hermes Gateway API unavailable at %s: %s", url, exc)

    if is_cancelled():
        return
    if language == "ko":
        fallback = f"{contact.name}입니다. \"{user_text}\" 잘 들었어요. 게이트웨이 API(:8642)가 오프라인이라 대기 모드로 응답 중이에요."
    else:
        fallback = f"This is {contact.name}. I heard \"{user_text}\". Gateway API (:8642) is offline, replying in standby mode."
    yield fallback, False


def create_coordinator_app(
    config: FaceConfig | None = None,
    *,
    contacts: ContactRegistry | None = None,
    speech: SpeechBackendManager | None = None,
    avatar: AvatarVoiceRunner | None = None,
) -> FastAPI:
    """Build the FastAPI application for the Hermes Face Coordinator (:8788)."""
    cfg = config or FaceConfig()
    contact_reg = contacts or ContactRegistry(default_language=cfg.language)
    speech_mgr = speech or SpeechBackendManager(
        default_language=cfg.language,
        preload_both=cfg.preload_both_languages,
    )
    avatar_runner = avatar or AvatarVoiceRunner(
        webrtc_port=cfg.webrtc_port,
        api_base_url=cfg.api_base_url,
    )

    state = FaceState(
        config=cfg,
        contacts=contact_reg,
        speech=speech_mgr,
        avatar=avatar_runner,
    )
    hub = ConnectionHub()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if cfg.preload_both_languages:
            speech_mgr.preload_background()
        try:
            yield
        finally:
            speech_mgr.close()

    app = FastAPI(title="Hermes Face Coordinator", version="0.2.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(https?://(127\.0\.0\.1|localhost)(:\d+)?|app://.*|file://.*|null)$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
    )
    app.state.call_state = state
    app.state.hub = hub

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "hermes-face",
            "language": state.speech.active_language,
            "contact": state.active_contact.id,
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

    @app.get("/api/avatar/status")
    async def avatar_status() -> dict[str, Any]:
        base = f"http://127.0.0.1:{state.config.webrtc_port}"
        live = False
        avatars: list[Any] = []
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                r = await client.get(f"{base}/avatars")
                if r.status_code == 200:
                    live = True
                    data = r.json()
                    avatars = data if isinstance(data, list) else data.get("avatars", [])
        except Exception:
            live = False
        return {
            "live": live,
            "webrtc_port": state.config.webrtc_port,
            "avatars": avatars,
            "runner": state.avatar.status().to_dict(),
        }

    @app.post("/api/avatar/offer")
    async def avatar_offer(body: dict[str, Any]) -> Response:
        base = f"http://127.0.0.1:{state.config.webrtc_port}"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.post(f"{base}/offer", json=body)
            return Response(content=r.content, status_code=r.status_code, media_type="application/json")
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"AvatarVoice WebRTC server unavailable: {exc}") from exc

    @app.post("/api/avatar/select")
    async def avatar_select(body: dict[str, Any]) -> dict[str, Any]:
        avatar_id = str(body.get("avatar") or "").strip()
        if not avatar_id:
            raise HTTPException(status_code=400, detail="Missing 'avatar' field")
        base = f"http://127.0.0.1:{state.config.webrtc_port}"
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.post(f"{base}/set-avatar", json={"avatar": avatar_id})
            return {"ok": r.status_code < 400, "avatar": avatar_id, "status_code": r.status_code}
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"AvatarVoice server unavailable: {exc}") from exc

    @app.post("/api/contact")
    async def switch_contact(body: dict[str, Any]) -> dict[str, Any]:
        target = body.get("contact")
        if target is None:
            raise HTTPException(status_code=400, detail="Missing 'contact' field")
        preset = state.contacts.get(target)
        if preset is None:
            raise HTTPException(status_code=404, detail=f"Unknown contact: {target}")
        state.next_turn_id()
        state.active_contact_id = preset.id
        state.call_started_at = time.time()
        state.avatar.swap_avatar(preset.avatar_asset)
        # Best-effort hot-swap photorealistic AvatarVoice face if live
        av_face = "ken" if preset.id == "dev" else "amber"
        try:
            async with httpx.AsyncClient(timeout=1.0) as client:
                await client.post(
                    f"http://127.0.0.1:{state.config.webrtc_port}/set-avatar",
                    json={"avatar": av_face},
                )
        except Exception:
            pass
        await hub.broadcast("contact_changed", {"contact": preset.to_dict(), "call_started_at": state.call_started_at})
        return {"ok": True, "contact": preset.to_dict()}

    @app.post("/api/call/reset")
    async def reset_call() -> dict[str, Any]:
        contact = state.active_contact
        state.next_turn_id()
        state.sessions.pop(contact.id, None)
        state.call_started_at = time.time()
        await hub.broadcast("call_reset", {"contact": contact.id, "call_started_at": state.call_started_at})
        return {"ok": True, "contact": contact.id}

    @app.post("/api/call/interrupt")
    async def interrupt_call() -> dict[str, Any]:
        tid = state.next_turn_id()
        await hub.broadcast("interrupted", {"turn_id": tid})
        return {"ok": True, "turn_id": tid}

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
        voice_id = str(body.get("voice_id") or state.active_contact.voice_id)
        result = await asyncio.to_thread(state.speech.synthesize, text, lang, voice_id)
        return Response(
            content=result.wav_bytes,
            media_type="audio/wav",
            headers={
                "X-Call-Backend": result.backend_name,
                "X-Call-Latency-Ms": f"{result.latency_ms:.1f}",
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
        contact = state.active_contact
        history = state.sessions.setdefault(contact.id, [])
        turn_id = state.next_turn_id()

        def _cancelled() -> bool:
            return state.active_turn_id != turn_id

        await hub.broadcast(
            "transcript",
            {"role": "user", "text": text, "contact": contact.id, "language": lang, "turn_id": turn_id},
        )

        sentences: list[str] = []
        gateway_connected = False
        first_tts_ms = 0.0
        last_backend = ""
        last_audio_b64 = ""

        async for sentence, gw_ok in stream_hermes_sentences(
            api_base_url=state.config.api_base_url,
            contact=contact,
            language=lang,
            history=history,
            user_text=text,
            is_cancelled=_cancelled,
        ):
            if _cancelled():
                break
            gateway_connected = gw_ok
            sentences.append(sentence)
            idx = len(sentences) - 1
            tts_res = await asyncio.to_thread(state.speech.synthesize, sentence, lang, contact.voice_id)
            if _cancelled():
                break
            if idx == 0:
                first_tts_ms = tts_res.latency_ms
            last_backend = tts_res.backend_name
            last_audio_b64 = base64.b64encode(tts_res.wav_bytes).decode("ascii")
            await hub.broadcast(
                "assistant_audio_chunk",
                {
                    "turn_id": turn_id,
                    "index": idx,
                    "contact": contact.id,
                    "language": lang,
                    "text": sentence,
                    "full_text": " ".join(sentences),
                    "audio_wav_b64": last_audio_b64,
                    "tts_latency_ms": round(tts_res.latency_ms, 1),
                    "tts_backend": tts_res.backend_name,
                },
            )

        full_reply = " ".join(sentences).strip()
        if full_reply and not _cancelled():
            history.append({"role": "user", "content": text})
            history.append({"role": "assistant", "content": full_reply})

        payload = {
            "ok": True,
            "turn_id": turn_id,
            "cancelled": _cancelled(),
            "contact": contact.id,
            "language": lang,
            "user_text": text,
            "reply": full_reply,
            "gateway_connected": gateway_connected,
            "audio_wav_b64": last_audio_b64,
            "tts_latency_ms": round(first_tts_ms, 1),
            "tts_backend": last_backend,
        }
        await hub.broadcast(
            "assistant_reply_done",
            {
                "turn_id": turn_id,
                "contact": contact.id,
                "language": lang,
                "reply": full_reply,
                "cancelled": _cancelled(),
            },
        )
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
        # Interrupt any currently speaking AI turn when a new user utterance arrives
        state.next_turn_id()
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
                state.speech.synthesize, ack_phrase, lang, state.active_contact.voice_id
            )
            event_data["ack_text"] = ack_phrase
            event_data["audio_wav_b64"] = base64.b64encode(tts_res.wav_bytes).decode("ascii")
            event_data["tts_latency_ms"] = round(tts_res.latency_ms, 1)

        state.last_tool_event = {k: v for k, v in event_data.items() if k != "audio_wav_b64"}
        await hub.broadcast("tool_event", event_data)
        return JSONResponse({"ok": True, "phase": phase, "tool_name": tool_name})

    @app.websocket("/ws/face")
    async def ws_face(ws: WebSocket) -> None:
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
                if msg_type == "set_contact" and "contact" in msg:
                    preset = state.contacts.get(msg["contact"])
                    if preset:
                        state.next_turn_id()
                        state.active_contact_id = preset.id
                        state.call_started_at = time.time()
                        state.avatar.swap_avatar(preset.avatar_asset)
                        await hub.broadcast(
                            "contact_changed",
                            {"contact": preset.to_dict(), "call_started_at": state.call_started_at},
                        )
                elif msg_type == "set_language" and "language" in msg:
                    lang = state.speech.set_language(str(msg["language"]))
                    await hub.broadcast("language_changed", {"language": lang})
                elif msg_type == "set_muted":
                    state.muted = bool(msg.get("muted"))
                    await hub.broadcast("mute_changed", {"muted": state.muted})
                elif msg_type == "interrupt":
                    tid = state.next_turn_id()
                    await hub.broadcast("interrupted", {"turn_id": tid})
                elif msg_type == "ping":
                    await ws.send_text(json.dumps({"type": "pong", "ts": time.time()}))
        except WebSocketDisconnect:
            hub.disconnect(ws)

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
