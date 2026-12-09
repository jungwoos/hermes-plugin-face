# Hermes Call (`hermes-plugin-call`)

An **ultra-minimal mobile voice call PWA** and **EN/KO real-time MLX speech + lip-sync avatar** plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent), built for effortless FaceTime-style voice calls over local Wi-Fi or **Tailscale**.

## Highlights

- **Ultra-Minimal Mobile Call Experience**:
  - Full-screen dark glassmorphic call screen focused on the avatar and live voice conversation.
  - Swipe left/right (or tap contact pills) to switch calls between **Aria** (Personal Assistant), **Dev** (Engineering & Research), and **Luma DJ** (YouTube Music).
  - Pre-bundled static PWA in `hermes_call/static/` with zero runtime external scripts.
- **Instant Tool-Wait Speech Acknowledgements (`pre_tool_call`)**:
  - Hooks Hermes's native `pre_tool_call` event to immediately speak `"잠시만요, 확인해 볼게요."` (KO) or `"Let me check on that."` (EN) while tools run.
- **Selectable Korean (`ko`) & English (`en`) MLX Speech Stacks**:
  - **KO (default)**: `mlx-whisper` (`whisper-large-v3-turbo`) + `Qwen3-TTS-0.6B` (`mlx-audio`)
  - **EN**: `Parakeet 0.6B v2` (`parakeet-mlx`) + `Gradium Phonon 31m-en`
  - Instant `KO` / `EN` switching directly from the call screen.
- **YouTube Music Control (`call_music_control`)**:
  - Ask **Luma DJ** to play, pause, skip, check now playing, adjust volume, or search tracks in your macOS browser's `music.youtube.com` tab.
- **Tailscale Remote Calling**:
  - `hermes call start --tailscale` runs `tailscale serve --bg 8787` for automatic HTTPS certificates (required for iOS Safari / Android Chrome microphone access) and exposes LAN + Tailscale (`100.x.y.z`) WebRTC ICE host candidates.

## Quick Start

```bash
# 1. Install isolated MLX speech & optional AvatarVoice runtime into ~/.hermes/call-runtime
hermes call setup --lang all --accept-cc-by-nc

# 2. Start the Call Coordinator (:8787)
hermes call start

# Or with Tailscale HTTPS for mobile calling:
hermes call start --tailscale

# 3. Diagnostics & speech benchmark
hermes call doctor
hermes call benchmark --lang all
```

## Security & License Disclosure

- **Plugin License**: `hermes-plugin-call` is licensed under **MIT**.
- **Optional Runtime (`CC BY-NC 4.0`)**: `hermes call setup` requires explicit consent (or `--accept-cc-by-nc`) before cloning `johnrobinsn/AvatarVoice` at pinned commit `0e4421228415751e2f3276dabb19ec8f35db3649` into `~/.hermes/call-runtime/` and downloading HuggingFace speech weights.
- **Network & Local Automation**:
  - `hermes call start` serves a local FastAPI/WebSocket server on `:8787` (and optionally `AvatarVoice` on `:8082`).
  - `--tailscale` invokes the local `tailscale serve --bg <port>` CLI on your private Tailnet.
  - `call_music_control` uses macOS `osascript` against open `music.youtube.com` browser tabs when requested.
  - Gateway API credentials are read exclusively via `agent.secret_scope.get_secret("API_SERVER_KEY")`.
