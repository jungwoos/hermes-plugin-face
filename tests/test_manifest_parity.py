"""Verify plugin.yaml declarations match register(ctx) registrations."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


class FakePluginContext:
    """Minimal stand-in for Hermes PluginContext to verify registrations."""

    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        self._settings = settings or {}
        self.tools: list[str] = []
        self.hooks: list[str] = []
        self.cli_commands: list[str] = []

    def get_config(self, key: str, default: Any = None) -> Any:
        return self._settings.get(key, default)

    def register_tool(self, *, name: str, **kwargs: Any) -> None:
        self.tools.append(name)

    def register_hook(self, hook_name: str, callback: Any, **kwargs: Any) -> None:
        assert callable(callback)
        self.hooks.append(hook_name)

    def register_cli_command(self, *, name: str, setup_fn: Any, handler_fn: Any, **kwargs: Any) -> None:
        assert callable(setup_fn)
        assert callable(handler_fn)
        self.cli_commands.append(name)


def _load_plugin_root_module():
    pkg_name = "hermes_plugin_call_testpkg"
    spec = importlib.util.spec_from_file_location(
        pkg_name,
        PLUGIN_ROOT / "__init__.py",
        submodule_search_locations=[str(PLUGIN_ROOT)],
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[pkg_name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_manifest_parity() -> None:
    manifest = yaml.safe_load((PLUGIN_ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    assert manifest["name"] == "call"
    assert manifest["kind"] == "standalone"
    assert manifest["manifest_version"] == 2
    assert manifest["config_schema"]["language"]["default"] == "ko"

    mod = _load_plugin_root_module()
    ctx = FakePluginContext()
    mod.register(ctx)

    assert sorted(ctx.tools) == sorted(manifest["provides_tools"])
    assert sorted(ctx.hooks) == sorted(manifest["provides_hooks"])
    assert ctx.cli_commands == ["call"]


def test_static_pwa_bundle_present() -> None:
    static_dir = PLUGIN_ROOT / "hermes_call" / "static"
    assert (static_dir / "index.html").is_file()
    assert (static_dir / "manifest.webmanifest").is_file()
    assert (static_dir / "sw.js").is_file()
    assert (static_dir / "assets" / "avatars" / "aria.svg").is_file()
    assert (static_dir / "assets" / "avatars" / "dev.svg").is_file()
    assert (static_dir / "assets" / "avatars" / "dj.svg").is_file()


def test_desktop_plugin_entry_present() -> None:
    desktop_entry = PLUGIN_ROOT / "desktop" / "plugin.js"
    assert desktop_entry.is_file()
    src = desktop_entry.read_text(encoding="utf-8")
    assert "@hermes/plugin-sdk" in src
    assert "export default" in src
