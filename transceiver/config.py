"""Configuration model and defaults for the Hermes Transceiver plugin."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

LanguageCode = Literal["ko", "en"]
VALID_LANGUAGES: tuple[LanguageCode, ...] = ("ko", "en")

DEFAULT_LANGUAGE: LanguageCode = "ko"
DEFAULT_PORT = 8787
DEFAULT_WEBRTC_PORT = 8082
DEFAULT_API_BASE_URL = "http://127.0.0.1:8642/v1"


def normalize_language(value: Any, fallback: LanguageCode = DEFAULT_LANGUAGE) -> LanguageCode:
    """Normalize a language identifier to 'ko' or 'en'."""
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in ("ko", "kr", "kor", "korean", "ko-kr"):
            return "ko"
        if cleaned in ("en", "us", "eng", "english", "en-us", "en-gb"):
            return "en"
    return fallback


def default_runtime_dir() -> Path:
    """Return the isolated runtime directory (~/.hermes/transceiver-runtime)."""
    return Path.home() / ".hermes" / "transceiver-runtime"


def default_data_dir() -> Path:
    """Return the plugin data directory (~/.hermes/plugin-data/transceiver)."""
    return Path.home() / ".hermes" / "plugin-data" / "transceiver"


@dataclass(frozen=True)
class TransceiverConfig:
    """Typed runtime configuration loaded from Hermes plugin settings or CLI flags."""

    language: LanguageCode = DEFAULT_LANGUAGE
    preload_both_languages: bool = True
    port: int = DEFAULT_PORT
    webrtc_port: int = DEFAULT_WEBRTC_PORT
    tailscale_https: bool = False
    api_base_url: str = DEFAULT_API_BASE_URL

    @classmethod
    def from_ctx(cls, ctx: Any) -> "TransceiverConfig":
        """Build configuration from a Hermes PluginContext."""
        if ctx is None or not hasattr(ctx, "get_config"):
            return cls()
        language = normalize_language(ctx.get_config("language", DEFAULT_LANGUAGE))
        preload = bool(ctx.get_config("preload_both_languages", True))
        try:
            port = int(ctx.get_config("port", DEFAULT_PORT))
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        try:
            webrtc_port = int(ctx.get_config("webrtc_port", DEFAULT_WEBRTC_PORT))
        except (TypeError, ValueError):
            webrtc_port = DEFAULT_WEBRTC_PORT
        tailscale_https = bool(ctx.get_config("tailscale_https", False))
        api_base_url = str(ctx.get_config("api_base_url", DEFAULT_API_BASE_URL) or DEFAULT_API_BASE_URL).rstrip("/")
        return cls(
            language=language,
            preload_both_languages=preload,
            port=port,
            webrtc_port=webrtc_port,
            tailscale_https=tailscale_https,
            api_base_url=api_base_url,
        )

    @property
    def coordinator_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"
