"""Hermes Agent plugin entrypoint for `hermes-plugin-call`."""

from __future__ import annotations

from typing import Any

from .hermes_call.cli import make_cli_handler, setup_cli_subparser
from .hermes_call.config import CallConfig
from .hermes_call.hooks import make_post_tool_call_hook, make_pre_tool_call_hook


def register(ctx: Any) -> None:
    """Register Hermes Call hooks and CLI subcommands on PluginContext."""

    def _get_config() -> CallConfig:
        return CallConfig.from_ctx(ctx)

    def _get_coordinator_url() -> str:
        return _get_config().coordinator_url

    ctx.register_hook("pre_tool_call", make_pre_tool_call_hook(_get_coordinator_url))
    ctx.register_hook("post_tool_call", make_post_tool_call_hook(_get_coordinator_url))

    ctx.register_cli_command(
        name="call",
        help="Ultra-minimal mobile voice call & MLX avatar controller (EN/KO + Tailscale)",
        setup_fn=setup_cli_subparser,
        handler_fn=make_cli_handler(_get_config),
        description="Manage the Hermes Call runtime, Coordinator server, contacts, and Tailscale HTTPS.",
    )
