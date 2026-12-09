"""Hermes Agent plugin entrypoint for `hermes-plugin-transceiver`."""

from __future__ import annotations

from typing import Any

from .transceiver.channels import ChannelRegistry
from .transceiver.cli import make_cli_handler, setup_cli_subparser
from .transceiver.config import TransceiverConfig
from .transceiver.hooks import make_post_tool_call_hook, make_pre_tool_call_hook
from .transceiver.tools import (
    MUSIC_CONTROL_SCHEMA,
    SWITCH_CHANNEL_SCHEMA,
    make_music_control_handler,
    make_switch_channel_handler,
)


def register(ctx: Any) -> None:
    """Register Transceiver tools, hooks, and CLI subcommands on Hermes PluginContext."""

    def _get_config() -> TransceiverConfig:
        return TransceiverConfig.from_ctx(ctx)

    def _get_coordinator_url() -> str:
        return _get_config().coordinator_url

    cfg = _get_config()
    channel_registry = ChannelRegistry(default_language=cfg.language)

    # 1. Tools declared in plugin.yaml -> provides_tools
    ctx.register_tool(
        name="transceiver_switch_channel",
        toolset="transceiver",
        schema=SWITCH_CHANNEL_SCHEMA,
        handler=make_switch_channel_handler(_get_coordinator_url, registry=channel_registry),
        description="Switch active 90s transceiver channel (CH 1/2/3) and/or EN/KO voice language.",
        emoji="📻",
    )
    ctx.register_tool(
        name="transceiver_music_control",
        toolset="transceiver",
        schema=MUSIC_CONTROL_SCHEMA,
        handler=make_music_control_handler(),
        description="Control YouTube Music playback in macOS browsers for CH 3 (NTV Radio).",
        emoji="🎵",
    )

    # 2. Hooks declared in plugin.yaml -> provides_hooks
    ctx.register_hook("pre_tool_call", make_pre_tool_call_hook(_get_coordinator_url))
    ctx.register_hook("post_tool_call", make_post_tool_call_hook(_get_coordinator_url))

    # 3. CLI command: `hermes transceiver <setup|start|stop|doctor|channel|benchmark>`
    ctx.register_cli_command(
        name="transceiver",
        help="90s retro transceiver voice & MLX avatar controller (EN/KO + Tailscale)",
        setup_fn=setup_cli_subparser,
        handler_fn=make_cli_handler(_get_config),
        description="Manage the Hermes Transceiver runtime, Coordinator server, channels, and Tailscale HTTPS.",
    )
