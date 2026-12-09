"""Unit tests for EN/KO SpeechBackend abstraction and SpeechBackendManager."""

from __future__ import annotations

from pathlib import Path

from hermes_face.runtime.speech_backends import (
    TOOL_ACK_PHRASES,
    EnParakeetPhononBackend,
    KoWhisperQwen3Backend,
    SpeechBackendManager,
    synthesize_sine_wav,
)


def test_default_language_and_dual_preload(tmp_path: Path) -> None:
    mgr = SpeechBackendManager(default_language="ko", preload_both=True, runtime_dir=tmp_path)
    assert mgr.active_language == "ko"
    assert isinstance(mgr.get_backend("ko"), KoWhisperQwen3Backend)
    assert isinstance(mgr.get_backend("en"), EnParakeetPhononBackend)
    assert mgr.get_backend("ko").is_warm is True
    assert mgr.get_backend("en").is_warm is True

    switched = mgr.set_language("en")
    assert switched == "en"
    assert mgr.active_language == "en"


def test_tool_ack_phrase_rotation(tmp_path: Path) -> None:
    mgr = SpeechBackendManager(default_language="ko", preload_both=True, runtime_dir=tmp_path)
    ko_1 = mgr.next_tool_ack_phrase("ko")
    ko_2 = mgr.next_tool_ack_phrase("ko")
    assert ko_1 in TOOL_ACK_PHRASES["ko"]
    assert ko_2 in TOOL_ACK_PHRASES["ko"]
    assert ko_1 != ko_2

    en_1 = mgr.next_tool_ack_phrase("en")
    assert en_1 in TOOL_ACK_PHRASES["en"]


def test_synthesize_fallback_returns_valid_wav(tmp_path: Path) -> None:
    mgr = SpeechBackendManager(default_language="ko", preload_both=False, runtime_dir=tmp_path)
    res = mgr.synthesize("테스트", language="ko")
    assert res.wav_bytes.startswith(b"RIFF")
    assert b"WAVE" in res.wav_bytes[:16]
    assert res.language == "ko"

    tone = synthesize_sine_wav(0.05)
    assert tone.startswith(b"RIFF")
