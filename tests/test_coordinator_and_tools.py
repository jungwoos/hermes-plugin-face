"""Tests for Coordinator FastAPI/WS, pre_tool_call hook, YouTube Music tool, and Tailscale helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from transceiver.config import TransceiverConfig
from transceiver.coordinator import create_coordinator_app
from transceiver.hooks import make_post_tool_call_hook, make_pre_tool_call_hook
from transceiver.runtime.speech_backends import SpeechBackendManager
from transceiver.tailscale import TailscaleStatus
from transceiver.tools import control_youtube_music


def test_coordinator_health_channel_language_and_tool_event(tmp_path: Path) -> None:
    cfg = TransceiverConfig(language="ko", port=8787, webrtc_port=8082)
    speech = SpeechBackendManager(default_language="ko", preload_both=True, runtime_dir=tmp_path)
    app = create_coordinator_app(cfg, speech=speech)
    client = TestClient(app)

    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["language"] == "ko"
    assert r.json()["channel"] == 1

    # Switch to CH 3 (NTV)
    r_ch = client.post("/api/channel", json={"channel": "ntv"})
    assert r_ch.status_code == 200
    assert r_ch.json()["channel"]["number"] == 3

    # Switch to EN
    r_lang = client.post("/api/language", json={"language": "en"})
    assert r_lang.status_code == 200
    assert r_lang.json()["language"] == "en"

    # WebSocket receives live tool_event with immediate ack phrase + WAV
    with client.websocket_connect("/ws/transceiver") as ws:
        init_msg = ws.receive_json()
        assert init_msg["type"] == "state"
        assert init_msg["data"]["active_channel"]["number"] == 3

        r_evt = client.post(
            "/api/internal/tool-event",
            json={"phase": "pre_tool_call", "tool_name": "transceiver_music_control", "task_id": "t1"},
        )
        assert r_evt.status_code == 200

        ws_evt = ws.receive_json()
        assert ws_evt["type"] == "tool_event"
        assert ws_evt["data"]["phase"] == "pre_tool_call"
        assert ws_evt["data"]["language"] == "en"
        assert ws_evt["data"]["ack_text"]
        assert ws_evt["data"]["audio_wav_b64"]


def test_pre_and_post_tool_call_hooks_are_non_blocking() -> None:
    recorded: list[tuple[str, dict[str, Any]]] = []

    def fake_notifier(url: str, payload: dict[str, Any]) -> None:
        recorded.append((url, payload))

    pre = make_pre_tool_call_hook(lambda: "http://127.0.0.1:8787", notifier=fake_notifier)
    post = make_post_tool_call_hook(lambda: "http://127.0.0.1:8787", notifier=fake_notifier)

    # Returning None guarantees Hermes proceeds without blocking
    assert pre(tool_name="web_search", args={"query": "hermes"}, task_id="abc") is None
    assert pre(tool_name="transceiver_switch_channel", args={"channel": "2"}, task_id="abc") is None
    assert post(tool_name="web_search", result="ok", task_id="abc") is None

    assert len(recorded) == 2
    assert recorded[0][1]["phase"] == "pre_tool_call"
    assert recorded[0][1]["tool_name"] == "web_search"
    assert recorded[1][1]["phase"] == "post_tool_call"


def test_youtube_music_control_mock_runner() -> None:
    def fake_runner(script: str) -> tuple[bool, str]:
        if 'tell application "Google Chrome"' in script:
            return True, '{"title":"Plastic Love","artist":"Mariya Takeuchi","state":"playing"}'
        return True, "NOT_RUNNING"

    res = control_youtube_music(action="status", browser="auto", runner=fake_runner)
    assert res["ok"] is True
    assert res["browser"] == "Google Chrome"
    assert res["now_playing"]["title"] == "Plastic Love"

    res_search = control_youtube_music(action="search_play", query="city pop 90s", runner=lambda s: (True, "opened"))
    assert res_search["ok"] is True
    assert "music.youtube.com/search?q=city+pop+90s" in res_search["url"]


def test_tailscale_ice_candidates_dedup() -> None:
    st = TailscaleStatus(
        installed=True,
        running=True,
        ipv4="100.88.12.34",
        dns_name="mac.tailnet.ts.net",
        https_url="https://mac.tailnet.ts.net",
        lan_ips=["192.168.1.42", "192.168.1.42"],
    )
    assert st.ice_host_candidates() == ["192.168.1.42", "100.88.12.34"]
