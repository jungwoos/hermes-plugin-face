"""Pluggable EN/KO SpeechBackend abstraction and isolated MLX runtime bridge."""

from __future__ import annotations

import abc
import base64
import io
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import LanguageCode, default_runtime_dir, normalize_language

TOOL_ACK_PHRASES: dict[LanguageCode, tuple[str, ...]] = {
    "ko": ("잠시만요, 확인해 볼게요.", "찾아볼게요."),
    "en": ("Let me check on that.", "One moment."),
}

KO_STT_MODEL = "mlx-community/whisper-large-v3-turbo"
KO_TTS_MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit"
EN_STT_MODEL = "mlx-community/parakeet-tdt-0.6b-v2"
EN_TTS_MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit"


@dataclass(frozen=True)
class TranscriptionResult:
    """Result from STT transcription."""

    text: str
    language: LanguageCode
    latency_ms: float
    backend_name: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SynthesisResult:
    """Result from TTS synthesis (16-bit PCM WAV bytes)."""

    wav_bytes: bytes
    sample_rate: int
    language: LanguageCode
    latency_ms: float
    backend_name: str
    voice_id: str = "default"
    metadata: dict[str, Any] = field(default_factory=dict)


def synthesize_sine_wav(duration_sec: float = 0.25, freq_hz: float = 520.0, sample_rate: int = 24000) -> bytes:
    """Generate a clean fallback PCM WAV chime when no local TTS engine is available."""
    n_samples = max(1, int(sample_rate * duration_sec))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_samples):
            envelope = min(1.0, i / 400.0, (n_samples - i) / 400.0)
            sample = int(8000 * envelope * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _macos_say_wav(text: str, language: LanguageCode, timeout: float = 15.0) -> bytes | None:
    """Fallback TTS via macOS `say` + `afconvert` -> 24kHz 16-bit mono WAV."""
    say_bin = shutil.which("say")
    afconvert_bin = shutil.which("afconvert")
    if not say_bin or not afconvert_bin:
        return None
    voice = "Yuna" if language == "ko" else "Samantha"
    with tempfile.TemporaryDirectory(prefix="hermes-call-tts-") as tmp:
        aiff_path = Path(tmp) / "out.aiff"
        wav_path = Path(tmp) / "out.wav"
        try:
            proc = subprocess.run(
                [say_bin, "-v", voice, "-o", str(aiff_path), text],
                capture_output=True,
                timeout=timeout,
                check=False,
            )
            if proc.returncode != 0 or not aiff_path.is_file():
                proc = subprocess.run(
                    [say_bin, "-o", str(aiff_path), text],
                    capture_output=True,
                    timeout=timeout,
                    check=False,
                )
            if proc.returncode != 0 or not aiff_path.is_file():
                return None
            conv = subprocess.run(
                [afconvert_bin, "-f", "WAVE", "-d", "LEI16@24000", "-c", "1", str(aiff_path), str(wav_path)],
                capture_output=True,
                timeout=timeout,
                check=False,
            )
            if conv.returncode == 0 and wav_path.is_file():
                return wav_path.read_bytes()
        except (OSError, subprocess.SubprocessError):
            return None
    return None


class _PersistentSpeechWorker:
    """Keeps ~/.hermes/call-runtime/speech_worker.py --daemon warm in memory.

    Eliminates 3-5s cold Python + MLX model reload latency on every STT/TTS turn.
    """

    def __init__(self, runtime_dir: Path) -> None:
        self._runtime_dir = runtime_dir
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None

    @property
    def runtime_python(self) -> Path:
        return self._runtime_dir / ".venv" / "bin" / "python"

    @property
    def worker_script(self) -> Path:
        return self._runtime_dir / "speech_worker.py"

    def is_available(self) -> bool:
        return self.runtime_python.is_file() and self.worker_script.is_file()

    def _ensure_started(self) -> subprocess.Popen[str] | None:
        if not self.is_available():
            return None
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")
        }
        try:
            self._proc = subprocess.Popen(
                [str(self.runtime_python), str(self.worker_script), "--daemon"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=clean_env,
                text=True,
                bufsize=1,
            )
            return self._proc
        except OSError:
            self._proc = None
            return None

    def call(self, command: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            proc = self._ensure_started()
            if proc is None or proc.stdin is None or proc.stdout is None:
                return None
            try:
                proc.stdin.write(json.dumps(command, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                if not line:
                    self.close()
                    return None
                return json.loads(line)
            except (OSError, ValueError, json.JSONDecodeError):
                self.close()
                return None

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()


class SpeechBackend(abc.ABC):
    """Abstract EN/KO speech adapter feeding audio into AvatarForcing."""

    language: LanguageCode
    name: str
    stt_model: str
    tts_model: str

    def __init__(
        self,
        runtime_dir: Path | None = None,
        worker: _PersistentSpeechWorker | None = None,
    ) -> None:
        self.runtime_dir = runtime_dir or default_runtime_dir()
        self._worker = worker or _PersistentSpeechWorker(self.runtime_dir)
        self._warm = False

    @property
    def runtime_python(self) -> Path:
        return self.runtime_dir / ".venv" / "bin" / "python"

    @property
    def is_runtime_available(self) -> bool:
        return self.runtime_python.is_file()

    @property
    def is_warm(self) -> bool:
        return self._warm

    def warmup(self) -> bool:
        self._warm = True
        return self.is_runtime_available

    def preload_models(self) -> bool:
        """Warm the persistent MLX worker in the background so the first utterance is fast."""
        if not self._worker.is_available():
            return False
        res = self._worker.call({"action": "warmup", "tts_model": self.tts_model})
        return bool(res and res.get("ok"))

    def info(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "language": self.language,
            "stt_model": self.stt_model,
            "tts_model": self.tts_model,
            "runtime_available": self.is_runtime_available,
            "warm": self._warm,
        }

    @abc.abstractmethod
    def transcribe(self, audio_bytes: bytes, mime_type: str = "audio/wav") -> TranscriptionResult:
        """Transcribe spoken audio bytes into text."""

    @abc.abstractmethod
    def synthesize(self, text: str, voice_id: str = "default") -> SynthesisResult:
        """Synthesize text into 16-bit PCM WAV bytes."""

    def _run_runtime_worker(self, command: dict[str, Any], timeout: float = 60.0) -> dict[str, Any] | None:
        """Invoke the persistent warm MLX worker inside ~/.hermes/call-runtime/.venv."""
        del timeout
        return self._worker.call(command)


class EnParakeetPhononBackend(SpeechBackend):
    """English ultra-low-latency stack: Parakeet 0.6B v2 (MLX) + Gradium Phonon 31m-en."""

    language: LanguageCode = "en"
    name = "en-parakeet-phonon"
    stt_model = EN_STT_MODEL
    tts_model = EN_TTS_MODEL

    def transcribe(self, audio_bytes: bytes, mime_type: str = "audio/wav") -> TranscriptionResult:
        t0 = time.perf_counter()
        if self.is_runtime_available:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tf.write(audio_bytes)
                tmp_path = Path(tf.name)
            try:
                res = self._run_runtime_worker(
                    {
                        "action": "stt",
                        "language": "en",
                        "model": self.stt_model,
                        "audio_path": str(tmp_path),
                    }
                )
                if res and res.get("ok"):
                    return TranscriptionResult(
                        text=str(res.get("text", "")).strip(),
                        language="en",
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                        backend_name=self.name,
                        metadata={"engine": res.get("engine", "parakeet-mlx")},
                    )
            finally:
                tmp_path.unlink(missing_ok=True)

        return TranscriptionResult(
            text="",
            language="en",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            backend_name=self.name,
            metadata={"fallback": "runtime-not-installed", "mime_type": mime_type},
        )

    def synthesize(self, text: str, voice_id: str = "default") -> SynthesisResult:
        t0 = time.perf_counter()
        cleaned = text.strip()
        if cleaned and self.is_runtime_available:
            res = self._run_runtime_worker(
                {
                    "action": "tts",
                    "language": "en",
                    "model": self.tts_model,
                    "text": cleaned,
                    "voice_id": voice_id,
                }
            )
            if res and res.get("ok") and res.get("wav_b64"):
                return SynthesisResult(
                    wav_bytes=base64.b64decode(res["wav_b64"]),
                    sample_rate=int(res.get("sample_rate", 24000)),
                    language="en",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                    backend_name=self.name,
                    voice_id=voice_id,
                    metadata={"engine": res.get("engine", "phonon-31m-en")},
                )

        fallback_wav = _macos_say_wav(cleaned or "Ready.", "en") if cleaned else None
        if fallback_wav is not None:
            return SynthesisResult(
                wav_bytes=fallback_wav,
                sample_rate=24000,
                language="en",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                backend_name=self.name,
                voice_id=voice_id,
                metadata={"engine": "macos-say-fallback"},
            )

        return SynthesisResult(
            wav_bytes=synthesize_sine_wav(0.18, freq_hz=620.0),
            sample_rate=24000,
            language="en",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            backend_name=self.name,
            voice_id=voice_id,
            metadata={"engine": "tone-fallback"},
        )


class KoWhisperQwen3Backend(SpeechBackend):
    """Korean high-quality MLX stack: mlx-whisper (large-v3-turbo) + Qwen3-TTS-0.6B (mlx-audio)."""

    language: LanguageCode = "ko"
    name = "ko-whisper-qwen3"
    stt_model = KO_STT_MODEL
    tts_model = KO_TTS_MODEL

    def transcribe(self, audio_bytes: bytes, mime_type: str = "audio/wav") -> TranscriptionResult:
        t0 = time.perf_counter()
        if self.is_runtime_available:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tf.write(audio_bytes)
                tmp_path = Path(tf.name)
            try:
                res = self._run_runtime_worker(
                    {
                        "action": "stt",
                        "language": "ko",
                        "model": self.stt_model,
                        "audio_path": str(tmp_path),
                    }
                )
                if res and res.get("ok"):
                    return TranscriptionResult(
                        text=str(res.get("text", "")).strip(),
                        language="ko",
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                        backend_name=self.name,
                        metadata={"engine": res.get("engine", "mlx-whisper")},
                    )
            finally:
                tmp_path.unlink(missing_ok=True)

        return TranscriptionResult(
            text="",
            language="ko",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            backend_name=self.name,
            metadata={"fallback": "runtime-not-installed", "mime_type": mime_type},
        )

    def synthesize(self, text: str, voice_id: str = "default") -> SynthesisResult:
        t0 = time.perf_counter()
        cleaned = text.strip()
        if cleaned and self.is_runtime_available:
            res = self._run_runtime_worker(
                {
                    "action": "tts",
                    "language": "ko",
                    "model": self.tts_model,
                    "text": cleaned,
                    "voice_id": voice_id,
                }
            )
            if res and res.get("ok") and res.get("wav_b64"):
                return SynthesisResult(
                    wav_bytes=base64.b64decode(res["wav_b64"]),
                    sample_rate=int(res.get("sample_rate", 24000)),
                    language="ko",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                    backend_name=self.name,
                    voice_id=voice_id,
                    metadata={"engine": res.get("engine", "mlx-audio-qwen3-tts")},
                )

        fallback_wav = _macos_say_wav(cleaned or "준비되었습니다.", "ko") if cleaned else None
        if fallback_wav is not None:
            return SynthesisResult(
                wav_bytes=fallback_wav,
                sample_rate=24000,
                language="ko",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                backend_name=self.name,
                voice_id=voice_id,
                metadata={"engine": "macos-say-fallback"},
            )

        return SynthesisResult(
            wav_bytes=synthesize_sine_wav(0.18, freq_hz=480.0),
            sample_rate=24000,
            language="ko",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            backend_name=self.name,
            voice_id=voice_id,
            metadata={"engine": "tone-fallback"},
        )


class SpeechBackendManager:
    """Manages active EN/KO SpeechBackends with optional dual-language memory residency."""

    def __init__(
        self,
        default_language: LanguageCode = "ko",
        preload_both: bool = True,
        runtime_dir: Path | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._runtime_dir = runtime_dir or default_runtime_dir()
        self._active_language: LanguageCode = normalize_language(default_language)
        self._preload_both = preload_both
        self._ack_index: dict[LanguageCode, int] = {"ko": 0, "en": 0}
        self._shared_worker = _PersistentSpeechWorker(self._runtime_dir)
        self._backends: dict[LanguageCode, SpeechBackend] = {
            "ko": KoWhisperQwen3Backend(runtime_dir=self._runtime_dir, worker=self._shared_worker),
            "en": EnParakeetPhononBackend(runtime_dir=self._runtime_dir, worker=self._shared_worker),
        }
        if preload_both:
            self._backends["ko"].warmup()
            self._backends["en"].warmup()
        else:
            self._backends[self._active_language].warmup()

    @property
    def active_language(self) -> LanguageCode:
        with self._lock:
            return self._active_language

    def set_language(self, language: str) -> LanguageCode:
        with self._lock:
            lang = normalize_language(language, fallback=self._active_language)
            self._active_language = lang
            if not self._backends[lang].is_warm:
                self._backends[lang].warmup()
            return lang

    def get_backend(self, language: LanguageCode | None = None) -> SpeechBackend:
        with self._lock:
            lang = normalize_language(language, fallback=self._active_language) if language else self._active_language
            backend = self._backends[lang]
            if not backend.is_warm:
                backend.warmup()
            return backend

    def next_tool_ack_phrase(self, language: LanguageCode | None = None) -> str:
        with self._lock:
            lang = normalize_language(language, fallback=self._active_language) if language else self._active_language
            phrases = TOOL_ACK_PHRASES[lang]
            idx = self._ack_index[lang] % len(phrases)
            self._ack_index[lang] = idx + 1
            return phrases[idx]

    def transcribe(
        self,
        audio_bytes: bytes,
        language: LanguageCode | None = None,
        mime_type: str = "audio/wav",
    ) -> TranscriptionResult:
        return self.get_backend(language).transcribe(audio_bytes, mime_type=mime_type)

    def synthesize(
        self,
        text: str,
        language: LanguageCode | None = None,
        voice_id: str = "default",
    ) -> SynthesisResult:
        return self.get_backend(language).synthesize(text, voice_id=voice_id)

    def preload_background(self) -> None:
        """Warm the persistent MLX worker in a background thread at server startup."""
        def _warm() -> None:
            self._backends[self._active_language].preload_models()

        threading.Thread(target=_warm, name="hermes-call-warmup", daemon=True).start()

    def close(self) -> None:
        """Shut down the persistent speech worker subprocess."""
        self._shared_worker.close()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active_language": self._active_language,
                "preload_both": self._preload_both,
                "runtime_dir": str(self._runtime_dir),
                "backends": {lang: b.info() for lang, b in self._backends.items()},
            }
