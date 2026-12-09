"""Tailscale discovery, ICE host candidate collection, and `tailscale serve` helper."""

from __future__ import annotations

import ipaddress
import json
import shutil
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MACOS_TAILSCALE_BIN = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")


def find_tailscale_binary() -> str | None:
    """Locate the `tailscale` CLI binary on PATH or inside Tailscale.app on macOS."""
    found = shutil.which("tailscale")
    if found:
        return found
    if MACOS_TAILSCALE_BIN.is_file():
        return str(MACOS_TAILSCALE_BIN)
    return None


def detect_lan_ips() -> list[str]:
    """Detect non-loopback private IPv4 LAN addresses for WebRTC host candidates."""
    candidates: list[str] = []

    # Primary outbound interface probe (no packet sent over UDP connect)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                candidates.append(ip)
    except OSError:
        pass

    try:
        hostname_ips = socket.gethostbyname_ex(socket.gethostname())[2]
        for ip in hostname_ips:
            if ip and not ip.startswith("127.") and ip not in candidates:
                try:
                    addr = ipaddress.ip_address(ip)
                    if addr.is_private:
                        candidates.append(ip)
                except ValueError:
                    continue
    except OSError:
        pass

    return candidates


@dataclass(frozen=True)
class TailscaleStatus:
    """Snapshot of local Tailscale daemon and MagicDNS state."""

    installed: bool
    binary: str | None = None
    running: bool = False
    ipv4: str | None = None
    dns_name: str | None = None
    https_url: str | None = None
    error: str | None = None
    lan_ips: list[str] = field(default_factory=list)

    def ice_host_candidates(self) -> list[str]:
        """Return ordered unique IPv4 host candidates (LAN first, then Tailscale 100.x.y.z)."""
        ips: list[str] = []
        for ip in self.lan_ips:
            if ip not in ips:
                ips.append(ip)
        if self.ipv4 and self.ipv4 not in ips:
            ips.append(self.ipv4)
        return ips

    def to_dict(self) -> dict[str, Any]:
        return {
            "installed": self.installed,
            "binary": self.binary,
            "running": self.running,
            "ipv4": self.ipv4,
            "dns_name": self.dns_name,
            "https_url": self.https_url,
            "error": self.error,
            "lan_ips": list(self.lan_ips),
            "ice_host_candidates": self.ice_host_candidates(),
        }


def get_tailscale_status(timeout: float = 3.0) -> TailscaleStatus:
    """Query `tailscale status --json` safely and extract Tailscale IPv4 + MagicDNS name."""
    lan_ips = detect_lan_ips()
    binary = find_tailscale_binary()
    if not binary:
        return TailscaleStatus(
            installed=False,
            running=False,
            error="tailscale CLI not found",
            lan_ips=lan_ips,
        )

    try:
        proc = subprocess.run(
            [binary, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return TailscaleStatus(
            installed=True,
            binary=binary,
            running=False,
            error=str(exc),
            lan_ips=lan_ips,
        )

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "tailscale status failed").strip()
        return TailscaleStatus(
            installed=True,
            binary=binary,
            running=False,
            error=err,
            lan_ips=lan_ips,
        )

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        return TailscaleStatus(
            installed=True,
            binary=binary,
            running=False,
            error=f"Invalid JSON from tailscale status: {exc}",
            lan_ips=lan_ips,
        )

    self_info = payload.get("Self") or {}
    ts_ips = self_info.get("TailscaleIPs") or []
    ipv4 = next((ip for ip in ts_ips if isinstance(ip, str) and "." in ip), None)
    dns_name = str(self_info.get("DNSName") or "").rstrip(".") or None
    backend_state = str(payload.get("BackendState") or "")
    running = backend_state == "Running" and ipv4 is not None
    https_url = f"https://{dns_name}" if (running and dns_name) else None

    return TailscaleStatus(
        installed=True,
        binary=binary,
        running=running,
        ipv4=ipv4,
        dns_name=dns_name,
        https_url=https_url,
        error=None if running else f"BackendState={backend_state or 'unknown'}",
        lan_ips=lan_ips,
    )


def configure_tailscale_serve(port: int, timeout: float = 8.0) -> tuple[bool, str]:
    """Run `tailscale serve --bg <port>` to expose the Coordinator with automatic HTTPS."""
    status = get_tailscale_status()
    if not status.installed or not status.binary:
        return False, "Tailscale CLI is not installed."
    if not status.running:
        return False, f"Tailscale is not running ({status.error or 'offline'})."

    try:
        proc = subprocess.run(
            [status.binary, "serve", "--bg", str(int(port))],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Failed to run tailscale serve: {exc}"

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return False, f"tailscale serve failed: {detail}"

    url = status.https_url or f"https://{status.ipv4}"
    return True, f"Tailscale HTTPS active at {url} -> 127.0.0.1:{port}"


def disable_tailscale_serve(timeout: float = 5.0) -> tuple[bool, str]:
    """Reset `tailscale serve` proxy rules."""
    binary = find_tailscale_binary()
    if not binary:
        return False, "Tailscale CLI is not installed."
    try:
        proc = subprocess.run(
            [binary, "serve", "reset"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "tailscale serve reset failed").strip()
    return True, "Tailscale serve reset."
