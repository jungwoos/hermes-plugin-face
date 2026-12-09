"""Swipeable voice call contacts and YAML override loader for Hermes Call."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from .config import LanguageCode, default_data_dir, normalize_language


@dataclass(frozen=True)
class ContactPreset:
    """Definition of a single voice call contact."""

    id: str
    index: int
    name: str
    subtitle: str
    language: LanguageCode
    voice_id: str
    avatar_asset: str
    system_prompt: str
    accent_color: str = "#34d399"
    glow_color: str = "rgba(52, 211, 153, 0.28)"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_CONTACTS: tuple[ContactPreset, ...] = (
    ContactPreset(
        id="aria",
        index=1,
        name="Aria",
        subtitle="Personal Assistant",
        language="ko",
        voice_id="aria-warm",
        avatar_asset="/assets/avatars/aria.svg",
        accent_color="#34d399",
        glow_color="rgba(52, 211, 153, 0.28)",
        system_prompt=(
            "You are Aria on a live mobile voice call with the user. "
            "Speak naturally, warmly, and concisely like a real phone conversation. "
            "Avoid markdown formatting or long lists unless explicitly requested."
        ),
    ),
    ContactPreset(
        id="dev",
        index=2,
        name="Dev",
        subtitle="Engineering & Research",
        language="ko",
        voice_id="dev-crisp",
        avatar_asset="/assets/avatars/dev.svg",
        accent_color="#60a5fa",
        glow_color="rgba(96, 165, 250, 0.28)",
        system_prompt=(
            "You are Dev, the user's engineering and research partner on a live voice call. "
            "Give clear, focused spoken summaries and confirm tool actions concisely."
        ),
    ),
    ContactPreset(
        id="dj",
        index=3,
        name="Luma DJ",
        subtitle="YouTube Music · Lounge",
        language="ko",
        voice_id="luma-dj",
        avatar_asset="/assets/avatars/dj.svg",
        accent_color="#c084fc",
        glow_color="rgba(192, 132, 252, 0.28)",
        system_prompt=(
            "You are Luma DJ on a live voice call, curating and controlling the user's YouTube Music. "
            "Use the `call_music_control` tool whenever asked to play, pause, skip, adjust volume, "
            "check now playing, or search a track on YouTube Music. Keep responses short and upbeat."
        ),
    ),
)


class ContactRegistry:
    """Loads built-in contacts with optional user overrides from contacts.yaml."""

    def __init__(
        self,
        default_language: LanguageCode = "ko",
        override_path: Path | None = None,
    ) -> None:
        self._default_language = normalize_language(default_language)
        self._override_path = override_path or (default_data_dir() / "contacts.yaml")
        self._contacts: dict[str, ContactPreset] = {}
        self.reload()

    def reload(self) -> None:
        """Load built-in contacts and merge any user-defined contacts.yaml overrides."""
        loaded: dict[str, ContactPreset] = {}
        for c in DEFAULT_CONTACTS:
            loaded[c.id] = ContactPreset(
                id=c.id,
                index=c.index,
                name=c.name,
                subtitle=c.subtitle,
                language=self._default_language,
                voice_id=c.voice_id,
                avatar_asset=c.avatar_asset,
                system_prompt=c.system_prompt,
                accent_color=c.accent_color,
                glow_color=c.glow_color,
            )

        if self._override_path.is_file():
            try:
                raw = yaml.safe_load(self._override_path.read_text(encoding="utf-8"))
            except Exception:
                raw = None
            items = raw.get("contacts", []) if isinstance(raw, dict) else []
            for idx, item in enumerate(items, start=1):
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                cid = str(item["id"]).strip().lower()
                base = loaded.get(cid)
                loaded[cid] = ContactPreset(
                    id=cid,
                    index=int(item.get("index") or (base.index if base else len(loaded) + idx)),
                    name=str(item.get("name") or (base.name if base else cid.title())),
                    subtitle=str(item.get("subtitle") or (base.subtitle if base else "Voice Contact")),
                    language=normalize_language(
                        item.get("language"),
                        fallback=base.language if base else self._default_language,
                    ),
                    voice_id=str(item.get("voice_id") or (base.voice_id if base else "default")),
                    avatar_asset=str(
                        item.get("avatar_asset")
                        or (base.avatar_asset if base else "/assets/avatars/aria.svg")
                    ),
                    system_prompt=str(
                        item.get("system_prompt")
                        or (base.system_prompt if base else "Speak concisely like a phone call.")
                    ),
                    accent_color=str(item.get("accent_color") or (base.accent_color if base else "#34d399")),
                    glow_color=str(item.get("glow_color") or (base.glow_color if base else "rgba(52, 211, 153, 0.28)")),
                )

        ordered = sorted(loaded.values(), key=lambda c: c.index)
        self._contacts = {c.id: c for c in ordered}

    def list_contacts(self) -> list[ContactPreset]:
        return list(self._contacts.values())

    def get(self, identifier: int | str) -> ContactPreset | None:
        """Resolve a contact by id ('aria', 'dev', 'dj'), name, or 1-based index."""
        if isinstance(identifier, int):
            for c in self._contacts.values():
                if c.index == identifier:
                    return c
            return None
        text = str(identifier).strip().lower()
        if text in self._contacts:
            return self._contacts[text]
        if text.isdigit():
            return self.get(int(text))
        for c in self._contacts.values():
            if c.name.lower() == text:
                return c
        return None
