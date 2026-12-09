"""CLI command handler for `hermes face <setup|start|stop|doctor|contact|benchmark>`."""

from __future__ import annotations

import argparse
import json
import os
import signal
import time
from pathlib import Path
from typing import Any

import httpx

from .config import FaceConfig, default_data_dir, normalize_language
from .contacts import ContactRegistry
from .coordinator import create_coordinator_app
from .runtime.avatar_runner import AvatarVoiceRunner
from .runtime.installer import runtime_status, setup_runtime
from .runtime.speech_backends import SpeechBackendManager
from .tailscale import configure_tailscale_serve, disable_tailscale_serve, get_tailscale_status


def _pid_file() -> Path:
    path = default_data_dir() / "coordinator.pid"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def setup_cli_subparser(parser: argparse.ArgumentParser) -> None:
    """Attach subcommands to `hermes face`."""
    sub = parser.add_subparsers(dest="face_cmd", metavar="<action>")

    p_setup = sub.add_parser("setup", help="Install isolated MLX speech & optional AvatarVoice runtime")
    p_setup.add_argument("--lang", choices=["all", "ko", "en"], default="all", help="Speech stacks to install")
    p_setup.add_argument("--accept-cc-by-nc", action="store_true", help="Accept CC BY-NC 4.0 terms for AvatarVoice")
    p_setup.add_argument("--skip-avatar", action="store_true", help="Skip cloning AvatarVoice (speech-only mode)")
    p_setup.add_argument("--no-prefetch", action="store_true", help="Skip downloading HuggingFace model weights now")
    p_setup.add_argument("--dry-run", action="store_true", help="Print plan without modifying files")

    p_start = sub.add_parser("start", help="Start the Hermes Face Coordinator & optional AvatarVoice server")
    p_start.add_argument("--port", type=int, default=None, help="Coordinator HTTP/WS port (default: 8788)")
    p_start.add_argument("--webrtc-port", type=int, default=None, help="AvatarVoice WebRTC port (default: 8082)")
    p_start.add_argument("--lang", choices=["ko", "en"], default=None, help="Initial voice language")
    p_start.add_argument("--tailscale", action="store_true", help="Enable `tailscale serve --bg <port>` HTTPS")
    p_start.add_argument("--no-avatar", action="store_true", help="Run Coordinator without launching AvatarVoice")

    sub.add_parser("stop", help="Stop a running Hermes Face Coordinator and reset Tailscale serve if active")

    sub.add_parser("doctor", help="Check Hermes Face runtime, speech backends, Tailscale, and Hermes Gateway API")

    p_contact = sub.add_parser("contact", help="List or switch active personas")
    p_contact.add_argument("contact_action", choices=["list", "set"], default="list", nargs="?")
    p_contact.add_argument("target", nargs="?", help="Contact id (aria/dev) or index when using `set`")

    p_bench = sub.add_parser("benchmark", help="Benchmark EN/KO TTS synthesis latency")
    p_bench.add_argument("--lang", choices=["all", "ko", "en"], default="all")


def _cmd_setup(args: argparse.Namespace) -> int:
    ok, logs = setup_runtime(
        lang=args.lang,
        install_avatar=not args.skip_avatar,
        accept_cc_by_nc=args.accept_cc_by_nc,
        prefetch_models=not args.no_prefetch,
        dry_run=args.dry_run,
    )
    for line in logs:
        print(line)
    return 0 if ok else 1


def _cmd_start(args: argparse.Namespace, base_config: FaceConfig) -> int:
    cfg = FaceConfig(
        language=normalize_language(args.lang, fallback=base_config.language) if args.lang else base_config.language,
        preload_both_languages=base_config.preload_both_languages,
        port=args.port or base_config.port,
        webrtc_port=args.webrtc_port or base_config.webrtc_port,
        tailscale_https=bool(args.tailscale or base_config.tailscale_https),
        api_base_url=base_config.api_base_url,
    )

    if cfg.tailscale_https:
        ok, msg = configure_tailscale_serve(cfg.port)
        print(f"[tailscale] {msg}")
        if not ok:
            print("[tailscale] Continuing on local network only.")

    avatar_runner = AvatarVoiceRunner(webrtc_port=cfg.webrtc_port, api_base_url=cfg.api_base_url)
    if not args.no_avatar and avatar_runner.is_available():
        av_state = avatar_runner.start()
        print(f"[avatar] running={av_state.running} port={av_state.port} candidates={av_state.ice_host_candidates}")
    else:
        print("[avatar] AvatarVoice subprocess skipped or not installed; running Call PWA + Speech mode.")

    app = create_coordinator_app(cfg, avatar=avatar_runner)
    pid_path = _pid_file()
    pid_path.write_text(str(os.getpid()), encoding="utf-8")

    ts = get_tailscale_status()
    print(f"[hermes-face] Face-to-Face UI: http://127.0.0.1:{cfg.port}")
    if ts.https_url and cfg.tailscale_https:
        print(f"[hermes-face] Tailscale HTTPS PWA: {ts.https_url}")
    print(f"[hermes-face] Active language: {cfg.language} | Gateway API: {cfg.api_base_url}")

    import uvicorn

    try:
        uvicorn.run(app, host="127.0.0.1", port=cfg.port, log_level="info")
    finally:
        avatar_runner.stop()
        pid_path.unlink(missing_ok=True)
    return 0


def _cmd_stop() -> int:
    pid_path = _pid_file()
    if pid_path.is_file():
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
            os.kill(pid, signal.SIGTERM)
            print(f"Stopped Hermes Call Coordinator (PID {pid}).")
        except (ValueError, ProcessLookupError, PermissionError) as exc:
            print(f"Could not stop PID from {pid_path}: {exc}")
        finally:
            pid_path.unlink(missing_ok=True)
    else:
        print("No running Hermes Call Coordinator PID found.")
    ok, msg = disable_tailscale_serve()
    if ok:
        print(msg)
    return 0


def _cmd_doctor(cfg: FaceConfig) -> int:
    rt = runtime_status()
    ts = get_tailscale_status()
    speech = SpeechBackendManager(default_language=cfg.language, preload_both=cfg.preload_both_languages)

    gateway_ok = False
    try:
        resp = httpx.get(f"{cfg.api_base_url.rstrip('/')}/models", timeout=1.5)
        gateway_ok = resp.status_code < 500
    except Exception:
        gateway_ok = False

    report = {
        "config": {
            "language": cfg.language,
            "preload_both_languages": cfg.preload_both_languages,
            "port": cfg.port,
            "webrtc_port": cfg.webrtc_port,
            "tailscale_https": cfg.tailscale_https,
            "api_base_url": cfg.api_base_url,
        },
        "gateway_reachable": gateway_ok,
        "runtime": rt,
        "speech": speech.status(),
        "tailscale": ts.to_dict(),
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def _cmd_contact(args: argparse.Namespace, cfg: FaceConfig) -> int:
    reg = ContactRegistry(default_language=cfg.language)
    if args.contact_action == "list" or not args.target:
        for c in reg.list_contacts():
            print(f"{c.index}. {c.name} ({c.id}) [{c.language}] — {c.subtitle}")
        return 0

    target = reg.get(args.target)
    if target is None:
        print(f"Unknown contact: {args.target}")
        return 1

    try:
        resp = httpx.post(f"{cfg.coordinator_url}/api/contact", json={"contact": target.id}, timeout=2.0)
        if resp.status_code == 200:
            print(f"Switched live call to {target.name} ({target.subtitle}).")
            return 0
    except Exception:
        pass
    print(f"Resolved contact: {target.name} ({target.id}) — start Coordinator to apply live.")
    return 0


def _cmd_benchmark(args: argparse.Namespace, cfg: FaceConfig) -> int:
    mgr = SpeechBackendManager(default_language=cfg.language, preload_both=True)
    langs = ("ko", "en") if args.lang == "all" else (args.lang,)
    samples = {
        "ko": "잠시만요, 확인해 볼게요. 음성 통화 연결되었습니다.",
        "en": "Let me check on that. Voice call connected and ready.",
    }
    for lang in langs:
        t0 = time.perf_counter()
        res = mgr.synthesize(samples[lang], language=lang)  # type: ignore[arg-type]
        elapsed = (time.perf_counter() - t0) * 1000.0
        print(
            f"[{lang}] backend={res.backend_name} engine={res.metadata.get('engine')} "
            f"bytes={len(res.wav_bytes)} latency={elapsed:.1f}ms"
        )
    return 0


def make_cli_handler(get_config: Any) -> Any:
    """Build the handler function for `ctx.register_cli_command('face', ...)`."""

    def handle_face_cli(args: argparse.Namespace) -> int:
        cfg = get_config()
        cmd = getattr(args, "face_cmd", None)
        if cmd == "setup":
            return _cmd_setup(args)
        if cmd == "start":
            return _cmd_start(args, cfg)
        if cmd == "stop":
            return _cmd_stop()
        if cmd == "doctor":
            return _cmd_doctor(cfg)
        if cmd == "contact":
            return _cmd_contact(args, cfg)
        if cmd == "benchmark":
            return _cmd_benchmark(args, cfg)
        print("Usage: hermes face {setup,start,stop,doctor,contact,benchmark}")
        return 0

    return handle_face_cli
