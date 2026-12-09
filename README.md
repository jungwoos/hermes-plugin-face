# Hermes Face (`hermes-plugin-face`)

A **full-duplex face-to-face voice & real-time lip-sync avatar** plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent) — available as both a **native Hermes Desktop plugin** and an **ultra-minimal mobile PWA** over local Wi-Fi or **Tailscale**.

## Highlights

- **Hands-Free Full-Duplex Conversation**:
  - One tap to enable continuous hands-free listening with adaptive VAD, 300ms pre-roll buffer, and instant **barge-in** (speaking interrupts the AI immediately).
  - Real-time **60fps audio-reactive lip-sync portrait avatar** with blinking, breathing, listening tilt, and thinking gaze.
  - Pre-bundled static PWA in `hermes_face/static/` + unified Hermes Desktop plugin in `desktop/plugin.js` (`Cmd+Shift+V`, sidebar route `/face`, dockable side pane).
- **Low-Latency Persistent MLX Speech & Streaming TTS**:
  - Persistent warm MLX daemon (`~/.hermes/face-runtime`) keeps models resident in Apple Silicon unified memory (~4x faster than cold starts).
  - Sentence-level streaming LLM → TTS pipeline for rapid time-to-first-audio.
  - **KO (default)**: `mlx-whisper` (`whisper-large-v3-turbo`) + `Qwen3-TTS-0.6B` (`mlx-audio`)
  - **EN**: `Parakeet 0.6B v2` (`parakeet-mlx`) + `Gradium Phonon 31m-en`
- **Instant Tool-Wait Speech Acknowledgements (`pre_tool_call`)**:
  - Hooks Hermes's native `pre_tool_call` event to immediately speak `"잠시만요, 확인해 볼게요."` (KO) or `"Let me check on that."` (EN) while tools run.
- **Tailscale Remote Access**:
  - `hermes face start --tailscale` runs `tailscale serve --bg 8788` for automatic HTTPS certificates (required for mobile Safari/Chrome microphone access) and exposes LAN + Tailscale (`100.x.y.z`) ICE host candidates.

## Quick Start

```bash
# Install from GitHub
hermes plugins install jungwoos/hermes-plugin-face

# 1. Install isolated MLX speech & optional AvatarVoice runtime into ~/.hermes/face-runtime
hermes face setup --lang all --accept-cc-by-nc

# 2. Start the Face Coordinator (:8788)
hermes face start

# Or with Tailscale HTTPS for mobile access:
hermes face start --tailscale

# 3. Diagnostics & speech benchmark
hermes face doctor
hermes face benchmark --lang all
```

## Security & License Disclosure

- **Plugin License**: `hermes-plugin-face` is licensed under **MIT**.
- **Optional Runtime (`CC BY-NC 4.0`)**: `hermes face setup` requires explicit consent (or `--accept-cc-by-nc`) before cloning `johnrobinsn/AvatarVoice` at pinned commit `0e4421228415751e2f3276dabb19ec8f35db3649` into `~/.hermes/face-runtime/` and downloading HuggingFace speech weights.
- **Network & Local Services**:
  - `hermes face start` serves a local FastAPI/WebSocket server on `:8788` (and optionally `AvatarVoice` on `:8082`).
  - `--tailscale` invokes the local `tailscale serve --bg <port>` CLI on your private Tailnet.
  - Gateway API credentials are read exclusively via `agent.secret_scope.get_secret("API_SERVER_KEY")`.
