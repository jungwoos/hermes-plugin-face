"""Radio channel presets and YAML override loader for Hermes Transceiver."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from .config import LanguageCode, default_data_dir, normalize_language


@dataclass(frozen=True)
class ChannelPreset:
    """Definition of a single transceiver radio channel."""

    number: int
    slug: str
    callsign: str
    name: str
    frequency_mhz: str
    role: str
    language: LanguageCode
    voice_id: str
    avatar_asset: str
    system_prompt: str
    accent_color: str = "#5bff94"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_CHANNELS: tuple[ChannelPreset, ...] = (
    ChannelPreset(
        number=1,
        slug="nous-girl",
        callsign="CH 1 · NOUS",
        name="Nous Girl",
        frequency_mhz="144.390",
        role="메인 음성 비서 (일정·질의·일상 대화)",
        language="ko",
        voice_id="nous-default",
        avatar_asset="/assets/avatars/ch1-nous.svg",
        accent_color="#5bff94",
        system_prompt=(
            "You are speaking over a 90s handheld transceiver on Channel 1 (Nous Girl). "
            "Keep responses concise, natural for voice playback, warm, and conversational. "
            "Avoid markdown tables or long code blocks unless asked."
        ),
    ),
    ChannelPreset(
        number=2,
        slug="ops",
        callsign="CH 2 · OPS",
        name="Ops Desk",
        frequency_mhz="146.520",
        role="코딩·리서치·시스템 오퍼레이션",
        language="ko",
        voice_id="ops-crisp",
        avatar_asset="/assets/avatars/ch2-ops.svg",
        accent_color="#ffb347",
        system_prompt=(
            "You are speaking over Channel 2 (Ops Desk) of a tactical 90s transceiver. "
            "Give crisp, structured engineering and research briefings suitable for spoken audio. "
            "Confirm tool actions succinctly."
        ),
    ),
    ChannelPreset(
        number=3,
        slug="ntv",
        callsign="CH 3 · NTV",
        name="NTV Radio",
        frequency_mhz="88.700",
        role="YouTube Music DJ & 브라우저 미디어 제어",
        language="ko",
        voice_id="ntv-dj",
        avatar_asset="/assets/avatars/ch3-ntv.svg",
        accent_color="#66d9ff",
        system_prompt=(
            "You are the late-night DJ on Channel 3 (NTV Radio). "
            "Use the `transceiver_music_control` tool whenever the listener asks to play, pause, "
            "skip, adjust volume, check what is playing, or search a track on YouTube Music. "
            "Keep banter short, upbeat, and radio-host style."
        ),
    ),
)


class ChannelRegistry:
    """Loads built-in channel presets with optional user overrides from channels.yaml."""

    def __init__(
        self,
        default_language: LanguageCode = "ko",
        override_path: Path | None = None,
    ) -> None:
        self._default_language = normalize_language(default_language)
        self._override_path = override_path or (default_data_dir() / "channels.yaml")
        self._channels: dict[int, ChannelPreset] = {}
        self.reload()

    def reload(self) -> None:
        """Load built-in channels and merge any user-defined channels.yaml overrides."""
        loaded: dict[int, ChannelPreset] = {}
        for ch in DEFAULT_CHANNELS:
            loaded[ch.number] = ChannelPreset(
                number=ch.number,
                slug=ch.slug,
                callsign=ch.callsign,
                name=ch.name,
                frequency_mhz=ch.frequency_mhz,
                role=ch.role,
                language=self._default_language,
                voice_id=ch.voice_id,
                avatar_asset=ch.avatar_asset,
                system_prompt=ch.system_prompt,
                accent_color=ch.accent_color,
            )

        if self._override_path.is_file():
            try:
                raw = yaml.safe_load(self._override_path.read_text(encoding="utf-8"))
            except Exception:
                raw = None
            items = raw.get("channels", []) if isinstance(raw, dict) else []
            for item in items:
                if not isinstance(item, dict) or "number" not in item:
                    continue
                try:
                    num = int(item["number"])
                except (TypeError, ValueError):
                    continue
                base = loaded.get(num)
                loaded[num] = ChannelPreset(
                    number=num,
                    slug=str(item.get("slug") or (base.slug if base else f"ch-{num}")),
                    callsign=str(item.get("callsign") or (base.callsign if base else f"CH {num}")),
                    name=str(item.get("name") or (base.name if base else f"Channel {num}")),
                    frequency_mhz=str(item.get("frequency_mhz") or (base.frequency_mhz if base else "145.000")),
                    role=str(item.get("role") or (base.role if base else "Custom channel")),
                    language=normalize_language(
                        item.get("language"),
                        fallback=base.language if base else self._default_language,
                    ),
                    voice_id=str(item.get("voice_id") or (base.voice_id if base else "default")),
                    avatar_asset=str(
                        item.get("avatar_asset")
                        or (base.avatar_asset if base else "/assets/avatars/ch1-nous.svg")
                    ),
                    system_prompt=str(
                        item.get("system_prompt")
                        or (base.system_prompt if base else "Respond concisely for voice radio.")
                    ),
                    accent_color=str(item.get("accent_color") or (base.accent_color if base else "#5bff94")),
                )

        self._channels = dict(sorted(loaded.items()))

    def list_channels(self) -> list[ChannelPreset]:
        return list(self._channels.values())

    def get(self, identifier: int | str) -> ChannelPreset | None:
        """Resolve a channel by number, 'ch1'/'1', or slug."""
        if isinstance(identifier, int):
            return self._channels.get(identifier)
        text = str(identifier).strip().lower()
        if text.startswith("ch"):
            text = text[2:].strip()
        if text.isdigit():
            return self._channels.get(int(text))
        for ch in self._channels.values():
            if ch.slug.lower() == text or ch.name.lower() == text:
                return ch
        return None
