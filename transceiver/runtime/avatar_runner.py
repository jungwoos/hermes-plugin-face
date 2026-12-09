"""Subprocess supervisor for the optional AvatarVoice WebRTC media server."""

from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import default_runtime_dir
from ..tailscale import get_tailscale_status


@dataclass
class AvatarServerState:
    """Live state of the optional AvatarVoice media server."""

    running: bool
    pid: int | None
    port: int
    avatar_asset: str | None
    ice_host_candidates: list[str]
    available: bool
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "pid": self.pid,
            "port": self.port,
            "avatar_asset": self.avatar_asset,
            "ice_host_candidates": list(self.ice_host_candidates),
            "available": self.available,
            "reason": self.reason,
        }


class AvatarVoiceRunner:
    """Manages ~/.hermes/transceiver-runtime/AvatarVoice process lifecycle and avatar hot-swap."""

    def __init__(self, webrtc_port: int = 8082, runtime_dir: Path | None = None) -> None:
        self.webrtc_port = webrtc_port
        self.runtime_dir = runtime_dir or default_runtime_dir()
        self._proc: subprocess.Popen[str] | None = None
        self._current_avatar: str | None = None

    @property
    def avatar_repo_dir(self) -> Path:
        return self.runtime_dir / "AvatarVoice"

    @property
    def runtime_python(self) -> Path:
        return self.runtime_dir / ".venv" / "bin" / "python"

    def is_available(self) -> bool:
        return self.runtime_python.is_file() and self.avatar_repo_dir.is_dir()

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _find_entrypoint(self) -> Path | None:
        for candidate in ("server.py", "app.py", "main.py", "webrtc_server.py"):
            path = self.avatar_repo_dir / candidate
            if path.is_file():
                return path
        return None

    def start(self, avatar_asset: str | None = None) -> AvatarServerState:
        """Launch AvatarVoice WebRTC media server with LAN + Tailscale ICE host candidates."""
        ts = get_tailscale_status()
        candidates = ts.ice_host_candidates()
        self._current_avatar = avatar_asset

        if not self.is_available():
            return AvatarServerState(
                running=False,
                pid=None,
                port=self.webrtc_port,
                avatar_asset=avatar_asset,
                ice_host_candidates=candidates,
                available=False,
                reason="AvatarVoice runtime not installed. Run `hermes transceiver setup`.",
            )

        if self.is_running():
            return self.status()

        entry = self._find_entrypoint()
        if entry is None:
            return AvatarServerState(
                running=False,
                pid=None,
                port=self.webrtc_port,
                avatar_asset=avatar_asset,
                ice_host_candidates=candidates,
                available=True,
                reason=f"No server entrypoint found in {self.avatar_repo_dir}",
            )

        env = os.environ.copy()
        env["PORT"] = str(self.webrtc_port)
        env["AVATAR_WEBRTC_PORT"] = str(self.webrtc_port)
        if candidates:
            env["AVATAR_ICE_HOST_CANDIDATES"] = ",".join(candidates)
        if avatar_asset:
            env["AVATAR_IMAGE"] = avatar_asset

        self._proc = subprocess.Popen(
            [str(self.runtime_python), str(entry)],
            cwd=str(self.avatar_repo_dir),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return self.status()

    def swap_avatar(self, avatar_asset: str) -> AvatarServerState:
        """Update the active avatar asset for channel switching."""
        self._current_avatar = avatar_asset
        return self.status()

    def stop(self) -> None:
        """Gracefully terminate the AvatarVoice subprocess if running."""
        if self._proc is None:
            return
        if self._proc.poll() is None:
            try:
                self._proc.send_signal(signal.SIGTERM)
                self._proc.wait(timeout=5.0)
            except (OSError, subprocess.TimeoutExpired):
                self._proc.kill()
        self._proc = None

    def status(self) -> AvatarServerState:
        ts = get_tailscale_status()
        running = self.is_running()
        return AvatarServerState(
            running=running,
            pid=self._proc.pid if running and self._proc else None,
            port=self.webrtc_port,
            avatar_asset=self._current_avatar,
            ice_host_candidates=ts.ice_host_candidates(),
            available=self.is_available(),
            reason=None if running else ("ready" if self.is_available() else "not-installed"),
        )
