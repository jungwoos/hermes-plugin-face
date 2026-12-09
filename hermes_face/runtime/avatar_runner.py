"""Subprocess supervisor for the photorealistic AvatarVoice (AvatarForcing MLX) WebRTC server."""

from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import DEFAULT_API_BASE_URL, default_runtime_dir
from ..tailscale import get_tailscale_status


@dataclass
class AvatarServerState:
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
    """Manages ~/.hermes/face-runtime/AvatarVoice (`voicechat.server`) lifecycle and avatar hot-swap."""

    def __init__(
        self,
        webrtc_port: int = 8082,
        runtime_dir: Path | None = None,
        api_base_url: str = DEFAULT_API_BASE_URL,
    ) -> None:
        self.webrtc_port = webrtc_port
        self.runtime_dir = runtime_dir or default_runtime_dir()
        self.api_base_url = api_base_url
        self._proc: subprocess.Popen[str] | None = None
        self._current_avatar: str | None = None

    @property
    def avatar_repo_dir(self) -> Path:
        return self.runtime_dir / "AvatarVoice"

    @property
    def avatar_venv_python(self) -> Path:
        # AvatarVoice installs its own isolated uv venv at AvatarVoice/.venv
        dedicated = self.avatar_repo_dir / ".venv" / "bin" / "python"
        if dedicated.is_file():
            return dedicated
        return self.runtime_dir / ".venv" / "bin" / "python"

    @property
    def models_ready(self) -> bool:
        pretrained = self.avatar_repo_dir / "avatarforcing" / "pretrained_dir"
        return pretrained.is_dir() and any(pretrained.iterdir())

    def is_available(self) -> bool:
        return (
            self.avatar_venv_python.is_file()
            and (self.avatar_repo_dir / "voicechat" / "server.py").is_file()
            and self.models_ready
        )

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, avatar_asset: str | None = None) -> AvatarServerState:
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
                reason="AvatarVoice MLX weights not installed. Run `hermes face setup --accept-cc-by-nc`.",
            )

        if self.is_running():
            return self.status()

        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")
        }
        clean_env["AF_PORT"] = str(self.webrtc_port)
        clean_env["AF_LLM_BASE_URL"] = self.api_base_url
        clean_env["AF_LLM_MODEL"] = "hermes-agent"
        if candidates:
            clean_env["AVATAR_ICE_HOST_CANDIDATES"] = ",".join(candidates)

        log_path = self.runtime_dir / "avatarvoice.log"
        log_file = open(log_path, "a", encoding="utf-8")
        try:
            self._proc = subprocess.Popen(
                [str(self.avatar_venv_python), "-m", "voicechat.server", "--port", str(self.webrtc_port)],
                cwd=str(self.avatar_repo_dir),
                env=clean_env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                text=True,
            )
        finally:
            log_file.close()
        return self.status()

    def swap_avatar(self, avatar_asset: str) -> AvatarServerState:
        self._current_avatar = avatar_asset
        return self.status()

    def stop(self) -> None:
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
