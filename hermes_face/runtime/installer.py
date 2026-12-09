"""Isolated runtime installer for ~/.hermes/face-runtime."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import default_runtime_dir
from .speech_backends import (
    EN_STT_MODEL,
    EN_TTS_MODEL,
    KO_STT_MODEL,
    KO_TTS_MODEL,
)

AVATAR_VOICE_REPO = "https://github.com/johnrobinsn/AvatarVoice.git"
AVATAR_VOICE_PINNED_SHA = "0e4421228415751e2f3276dabb19ec8f35db3649"

CC_BY_NC_NOTICE = """
==============================================================================
  OPTIONAL MEDIA RUNTIME LICENSE NOTICE (CC BY-NC 4.0)
==============================================================================
  `hermes-plugin-face` itself is MIT-licensed.
  Installing the optional local lip-sync avatar engine (`AvatarVoice` /
  `AvatarForcing`) downloads third-party weights and code licensed under
  Creative Commons Attribution-NonCommercial 4.0 (CC BY-NC 4.0) for personal /
  non-commercial use only.

  Runtime directory: ~/.hermes/face-runtime
    - KO STT: mlx-community/whisper-large-v3-turbo (MIT)
    - KO TTS: mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit (Apache-2.0)
    - EN STT: mlx-community/parakeet-tdt-0.6b-v2 (CC-BY-4.0)
    - EN TTS: gradium/phonon-31m-en (Apache-2.0)
    - Avatar: johnrobinsn/AvatarVoice @ 0e4421228415751e2f3276dabb19ec8f35db3649 (CC BY-NC 4.0)
==============================================================================
""".strip()

SPEECH_WORKER_SOURCE = '''#!/usr/bin/env python3
"""Persistent & one-shot MLX STT/TTS worker invoked by Hermes Call Plugin."""
from __future__ import annotations

import base64
import io
import json
import sys
import wave

_TTS_CACHE: dict[str, object] = {}
_PARAKEET_CACHE: dict[str, object] = {}


def _numpy_to_wav_bytes(audio_array, sample_rate: int = 24000) -> bytes:
    import numpy as np

    arr = np.asarray(audio_array, dtype=np.float32).reshape(-1)
    arr = np.clip(arr, -1.0, 1.0)
    pcm = (arr * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _get_tts_model(model: str):
    if model not in _TTS_CACHE:
        from mlx_audio.tts.utils import load_model

        _TTS_CACHE[model] = load_model(model)
    return _TTS_CACHE[model]


def handle_stt(req: dict) -> dict:
    lang = req.get("language", "ko")
    audio_path = req["audio_path"]
    model = req["model"]

    if lang == "ko":
        import mlx_whisper

        out = mlx_whisper.transcribe(audio_path, path_or_hf_repo=model, language="ko")
        return {"ok": True, "text": (out.get("text") or "").strip(), "engine": "mlx-whisper"}

    try:
        if model not in _PARAKEET_CACHE:
            from parakeet_mlx import from_pretrained

            _PARAKEET_CACHE[model] = from_pretrained(model)
        stt = _PARAKEET_CACHE[model]
        result = stt.transcribe(audio_path)
        text = getattr(result, "text", str(result))
        return {"ok": True, "text": text.strip(), "engine": "parakeet-mlx"}
    except Exception:
        import mlx_whisper

        out = mlx_whisper.transcribe(
            audio_path,
            path_or_hf_repo="mlx-community/whisper-large-v3-turbo",
            language="en",
        )
        return {"ok": True, "text": (out.get("text") or "").strip(), "engine": "mlx-whisper-en-fallback"}


def handle_tts(req: dict) -> dict:
    lang = req.get("language", "ko")
    text = req["text"]
    model = req["model"]
    requested_voice = str(req.get("voice_id") or "").strip().lower()

    tts_model = _get_tts_model(model)
    supported = [s.lower() for s in (getattr(tts_model, "supported_speakers", None) or [])]

    # Map persona voice IDs to fixed CustomVoice speakers so the voice never drifts across turns
    voice_aliases = {
        "aria": "sohee",
        "aria-warm": "sohee",
        "default": "sohee",
        "dev": "aiden",
        "dev-crisp": "aiden",
    }
    speaker = voice_aliases.get(requested_voice, requested_voice)
    if supported:
        if speaker not in supported:
            speaker = "sohee" if "sohee" in supported else supported[0]
    else:
        speaker = None

    chunks = []
    sample_rate = getattr(tts_model, "sample_rate", 24000) or 24000
    gen_kwargs = {
        "text": text,
        "lang_code": "korean" if lang == "ko" else "english",
        "temperature": 0.45,
    }
    if speaker:
        gen_kwargs["voice"] = speaker
    for result in tts_model.generate(**gen_kwargs):
        audio = getattr(result, "audio", result)
        sr = getattr(result, "sample_rate", None)
        if sr:
            sample_rate = int(sr)
        chunks.append(audio)

    import numpy as np

    merged = np.concatenate([np.asarray(c, dtype=np.float32).reshape(-1) for c in chunks])
    wav_bytes = _numpy_to_wav_bytes(merged, sample_rate=sample_rate)
    return {
        "ok": True,
        "wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
        "sample_rate": int(sample_rate),
        "voice": speaker or "default",
        "engine": f"mlx-audio:{model}",
    }


def _dispatch(req: dict) -> dict:
    action = req.get("action")
    try:
        if action == "stt":
            return handle_stt(req)
        if action == "tts":
            return handle_tts(req)
        if action == "warmup":
            model = req.get("tts_model")
            if model:
                _get_tts_model(model)
            return {"ok": True, "warmed": model}
        if action == "ping":
            return {"ok": True, "python": sys.version}
        return {"ok": False, "error": f"Unknown action: {action}"}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def main() -> int:
    if "--daemon" in sys.argv:
        # Redirect accidental library prints to stderr so stdout stays pure JSONL
        real_stdout = sys.stdout
        sys.stdout = sys.stderr
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                res = {"ok": False, "error": f"Invalid JSON: {exc}"}
            else:
                res = _dispatch(req)
            real_stdout.write(json.dumps(res, ensure_ascii=False) + "\\n")
            real_stdout.flush()
        return 0

    raw = sys.stdin.read()
    req = json.loads(raw)
    res = _dispatch(req)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
'''


@dataclass(frozen=True)
class InstallPlan:
    runtime_dir: Path
    languages: tuple[str, ...]
    install_avatar: bool
    python_version: str = "3.12"
    dry_run: bool = False


def find_uv_binary() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "uv"
    if candidate.is_file():
        return str(candidate)
    return None


def _run_cmd(args: list[str], cwd: Path | None = None, timeout: float = 600.0) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode == 0, output.strip()


def require_cc_by_nc_consent(accepted_flag: bool) -> tuple[bool, str]:
    if accepted_flag:
        return True, "CC BY-NC 4.0 consent confirmed via --accept-cc-by-nc."
    if not sys.stdin.isatty():
        return (
            False,
            "Non-interactive session detected. Re-run with `--accept-cc-by-nc` after reviewing "
            "the CC BY-NC 4.0 license notice for AvatarVoice/AvatarForcing.",
        )
    print(CC_BY_NC_NOTICE)
    try:
        answer = input("Do you accept the CC BY-NC 4.0 terms for the local media runtime? [y/N]: ").strip().lower()
    except EOFError:
        return False, "No interactive input available; pass --accept-cc-by-nc to confirm."
    if answer in ("y", "yes"):
        return True, "Consent accepted."
    return False, "Setup cancelled by user."


def runtime_status(runtime_dir: Path | None = None) -> dict[str, Any]:
    root = runtime_dir or default_runtime_dir()
    venv_python = root / ".venv" / "bin" / "python"
    avatar_dir = root / "AvatarVoice"
    manifest_path = root / "runtime-manifest.json"
    worker_path = root / "speech_worker.py"
    manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            manifest = {}

    return {
        "runtime_dir": str(root),
        "uv_binary": find_uv_binary(),
        "venv_ready": venv_python.is_file(),
        "worker_ready": worker_path.is_file(),
        "avatar_repo_ready": (avatar_dir / ".git").exists(),
        "manifest": manifest,
    }


def setup_runtime(
    *,
    runtime_dir: Path | None = None,
    lang: str = "all",
    install_avatar: bool = True,
    accept_cc_by_nc: bool = False,
    prefetch_models: bool = True,
    dry_run: bool = False,
) -> tuple[bool, list[str]]:
    logs: list[str] = []
    root = runtime_dir or default_runtime_dir()
    languages = ("ko", "en") if lang == "all" else (lang,)

    if install_avatar and not dry_run:
        ok, msg = require_cc_by_nc_consent(accept_cc_by_nc)
        logs.append(msg)
        if not ok:
            return False, logs

    uv_bin = find_uv_binary()
    if not uv_bin:
        return False, ["`uv` is required to create ~/.hermes/face-runtime. Install uv first."]

    plan = InstallPlan(
        runtime_dir=root,
        languages=languages,
        install_avatar=install_avatar,
        dry_run=dry_run,
    )
    logs.append(
        f"Runtime dir: {plan.runtime_dir} | languages={','.join(plan.languages)} | avatar={plan.install_avatar}"
    )
    if dry_run:
        logs.append("[dry-run] Would create uv venv, install MLX STT/TTS packages, and clone pinned AvatarVoice.")
        return True, logs

    root.mkdir(parents=True, exist_ok=True)
    venv_dir = root / ".venv"
    venv_python = venv_dir / "bin" / "python"

    if not venv_python.is_file():
        ok, out = _run_cmd([uv_bin, "venv", "--python", plan.python_version, str(venv_dir)], timeout=180.0)
        if not ok:
            ok, out = _run_cmd([uv_bin, "venv", str(venv_dir)], timeout=180.0)
        if not ok:
            logs.append(f"Failed to create uv venv: {out}")
            return False, logs
        logs.append(f"Created isolated venv at {venv_dir}")
    else:
        logs.append(f"Reusing existing venv at {venv_dir}")

    packages = ["numpy", "soundfile", "huggingface_hub"]
    if "ko" in languages:
        packages.extend(["mlx-whisper", "mlx-audio"])
    if "en" in languages:
        packages.extend(["parakeet-mlx", "mlx-audio"])
    packages = list(dict.fromkeys(packages))
    ok, out = _run_cmd([uv_bin, "pip", "install", "--python", str(venv_python), *packages], timeout=600.0)
    if not ok:
        logs.append(f"Failed installing MLX speech packages: {out[-800:]}")
        return False, logs
    logs.append(f"Installed MLX speech packages: {', '.join(packages)}")

    worker_path = root / "speech_worker.py"
    worker_path.write_text(SPEECH_WORKER_SOURCE, encoding="utf-8")
    os.chmod(worker_path, 0o755)
    logs.append(f"Installed speech worker: {worker_path}")

    avatar_dir = root / "AvatarVoice"
    if install_avatar:
        if not (avatar_dir / ".git").exists():
            ok, out = _run_cmd(["git", "clone", AVATAR_VOICE_REPO, str(avatar_dir)], timeout=300.0)
            if not ok:
                logs.append(f"Failed cloning AvatarVoice: {out[-600:]}")
                return False, logs
        ok, out = _run_cmd(["git", "checkout", AVATAR_VOICE_PINNED_SHA], cwd=avatar_dir, timeout=60.0)
        if not ok:
            logs.append(f"Failed checking out AvatarVoice SHA {AVATAR_VOICE_PINNED_SHA}: {out}")
            return False, logs
        logs.append(f"Pinned AvatarVoice @ {AVATAR_VOICE_PINNED_SHA[:12]}")

    prefetched: list[str] = []
    if prefetch_models:
        models_to_fetch: list[str] = []
        if "ko" in languages:
            models_to_fetch.extend([KO_STT_MODEL, KO_TTS_MODEL])
        if "en" in languages:
            models_to_fetch.extend([EN_STT_MODEL])
        for repo_id in models_to_fetch:
            code = f"from huggingface_hub import snapshot_download; print(snapshot_download({repo_id!r}))"
            ok, out = _run_cmd([str(venv_python), "-c", code], timeout=900.0)
            if ok:
                prefetched.append(repo_id)
                logs.append(f"Prefetched model: {repo_id}")
            else:
                logs.append(f"Warning: could not prefetch {repo_id} now ({out[-240:]})")

    manifest = {
        "schema_version": 1,
        "languages": list(languages),
        "install_avatar": install_avatar,
        "avatar_repo": AVATAR_VOICE_REPO if install_avatar else None,
        "avatar_sha": AVATAR_VOICE_PINNED_SHA if install_avatar else None,
        "cc_by_nc_accepted": bool(accept_cc_by_nc) if install_avatar else False,
        "models": {
            "ko_stt": KO_STT_MODEL,
            "ko_tts": KO_TTS_MODEL,
            "en_stt": EN_STT_MODEL,
            "en_tts": EN_TTS_MODEL,
        },
        "prefetched_models": prefetched,
    }
    (root / "runtime-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    logs.append("Saved runtime-manifest.json")
    return True, logs
