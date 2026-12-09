# Hermes Transceiver Plugin (`hermes-plugin-transceiver`)

A **90s retro handheld transceiver PWA** and **EN/KO real-time voice + MLX lip-sync avatar** plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent), designed for local LAN and **Tailscale** remote calling.

## Highlights

- **Hermes-Native Architecture (MIT)**:
  - Registers tools (`transceiver_switch_channel`, `transceiver_music_control`), hooks (`pre_tool_call`, `post_tool_call`), and CLI subcommands (`hermes transceiver ...`) strictly through Hermes's public `PluginContext` API.
  - Pre-bundled static 90s Transceiver PWA in `transceiver/static/` with zero runtime external script loading.
- **Instant Tool-Wait Speech Acknowledgements (`pre_tool_call`)**:
  - When Hermes invokes a tool, `pre_tool_call` triggers a non-blocking loopback notification so the transceiver speaks `"잠시만요, 확인해 볼게요."` (KO) or `"Let me check on that."` (EN) immediately while the tool runs.
- **Selectable Korean (`ko`) & English (`en`) MLX Speech Stacks**:
  - **KO (default)**: `mlx-whisper` (`whisper-large-v3-turbo`) + `Qwen3-TTS-0.6B` (`mlx-audio`)
  - **EN**: `Parakeet 0.6B v2` (`parakeet-mlx`) + `Gradium Phonon 31m-en`
  - Supports keeping both stacks warm in memory (`preload_both_languages: true`) for instant switching via the transceiver UI toggle or CLI.
- **Multi-Channel Radio Presets**:
  - **CH 1 · NOUS (`144.390 MHz`)**: Main voice assistant
  - **CH 2 · OPS (`146.520 MHz`)**: Coding & research operations desk
  - **CH 3 · NTV (`88.700 MHz`)**: YouTube Music DJ controlling macOS browser tabs via `transceiver_music_control`
- **Tailscale Remote Calling**:
  - `hermes transceiver start --tailscale` runs `tailscale serve --bg 8787` for automatic HTTPS certificates (required for mobile Safari/Chrome microphone access) and exposes both LAN and Tailscale (`100.x.y.z`) ICE host candidates.

## Installation

```bash
# Validate & install locally
hermes plugins validate /path/to/hermes-plugin-transceiver --install-deps
hermes plugins install /path/to/hermes-plugin-transceiver
hermes plugins enable transceiver
hermes plugins doctor transceiver
```

## Quick Start

```bash
# 1. Install isolated MLX speech & optional AvatarVoice runtime into ~/.hermes/transceiver-runtime
hermes transceiver setup --lang all --accept-cc-by-nc

# 2. Start the Transceiver Coordinator (:8787)
hermes transceiver start

# Or with Tailscale HTTPS for mobile PWA calling:
hermes transceiver start --tailscale

# 3. Diagnostics & speech benchmark
hermes transceiver doctor
hermes transceiver benchmark --lang all
```

## Configuration (`config.yaml`)

```yaml
plugins:
  entries:
    transceiver:
      enabled: true
      settings:
        language: "ko"                  # "ko" | "en"
        preload_both_languages: true    # Keep both EN & KO warm
        port: 8787                      # Coordinator + 90s PWA port
        webrtc_port: 8082               # Optional AvatarVoice WebRTC port
        tailscale_https: false          # Run `tailscale serve --bg <port>` on start
        api_base_url: "http://127.0.0.1:8642/v1"
```

## Security & License Disclosure

- **Plugin License**: `hermes-plugin-transceiver` itself is licensed under **MIT**.
- **Optional Runtime (`CC BY-NC 4.0`)**: Running `hermes transceiver setup` explicitly asks for consent (or requires `--accept-cc-by-nc`) before cloning `johnrobinsn/AvatarVoice` at a pinned 40-character commit SHA into `~/.hermes/transceiver-runtime/` and downloading HuggingFace speech weights. `AvatarVoice` / `AvatarForcing` weights are governed by **CC BY-NC 4.0** (non-commercial use).
- **Local Services & Network**:
  - `hermes transceiver start` binds a local HTTP/WebSocket server on port `8787` (and optionally launches `AvatarVoice` on `8082`).
  - With `--tailscale`, it invokes the local `tailscale serve --bg <port>` CLI to expose the Coordinator over your private Tailnet with HTTPS.
  - `transceiver_music_control` runs macOS `osascript` against open `music.youtube.com` browser tabs when requested by the user.
  - Hermes Gateway API authentication uses `agent.secret_scope.get_secret("API_SERVER_KEY")` only; the plugin never reads `.env` or credential files directly.
