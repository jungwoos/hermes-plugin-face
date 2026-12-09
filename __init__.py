"""Hermes Agent plugin entrypoint for `hermes-plugin-call`."""

from __future__ import annotations

from typing import Any

from .hermes_call.cli import make_cli_handler, setup_cli_subparser
from .hermes_call.config import CallConfig
from .hermes_call.contacts import ContactRegistry
from .hermes_call.hooks import make_post_tool_call_hook, make_pre_tool_call_hook
from .hermes_call.tools import (
    MUSIC_CONTROL_SCHEMA,
    SWITCH_CONTACT_SCHEMA,
    make_music_control_handler,
    make_switch_contact_handler,
)


def register(ctx: Any) -> None:
    """Register Hermes Call tools, hooks, and CLI subcommands on PluginContext."""

    def _get_config() -> CallConfig:
        return CallConfig.from_ctx(ctx)

    def _get_coordinator_url() -> str:
        return _get_config().coordinator_url

    cfg = _get_config()
    contact_registry = ContactRegistry(default_language=cfg.language)

    ctx.register_tool(
        name="call_switch_contact",
        toolset="call",
        schema=SWITCH_CONTACT_SCHEMA,
        handler=make_switch_contact_handler(_get_coordinator_url, registry=contact_registry),
        description="Switch active voice call contact (Aria, Dev, Luma DJ) and/or EN/KO voice language.",
        emoji="📞",
    )
    ctx.register_tool(
        name="call_music_control",
        toolset="call",
        schema=MUSIC_CONTROL_SCHEMA,
        handler=make_music_control_handler(),
        description="Control YouTube Music playback in macOS browsers for Luma DJ.",
        emoji="🎵",
    )

    ctx.register_hook("pre_tool_call", make_pre_tool_call_hook(_get_coordinator_url))
    ctx.register_hook("post_tool_call", make_post_tool_call_hook(_get_coordinator_url))

    ctx.register_cli_command(
        name="call",
        help="Ultra-minimal mobile voice call & MLX avatar controller (EN/KO + Tailscale)",
        setup_fn=setup_cli_subparser,
        handler_fn=make_cli_handler(_get_config),
        description="Manage the Hermes Call runtime, Coordinator server, contacts, and Tailscale HTTPS.",
    )
