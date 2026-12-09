import "./styles.css";
import { playBase64Wav, playRogerBeep, playSquelch, setRadioVolume } from "./audio";

interface ChannelInfo {
  number: number;
  slug: string;
  callsign: string;
  name: string;
  frequency_mhz: string;
  role: string;
  language: "ko" | "en";
  avatar_asset: string;
  accent_color: string;
}

interface TransceiverState {
  active_channel: ChannelInfo;
  channels: ChannelInfo[];
  language: "ko" | "en";
  ptt_mode: boolean;
  tailscale?: {
    running: boolean;
    https_url?: string | null;
    ipv4?: string | null;
  };
}

const elCallsign = document.getElementById("ch-callsign")!;
const elRole = document.getElementById("ch-role")!;
const elFreq = document.getElementById("ch-freq")!;
const elAvatarImg = document.getElementById("avatar-img") as HTMLImageElement;
const elAvatarFrame = document.getElementById("avatar-frame")!;
const elAvatarBadge = document.getElementById("avatar-badge")!;
const elBadgeLang = document.getElementById("badge-lang")!;
const elBadgeMode = document.getElementById("badge-mode")!;
const elBadgeNet = document.getElementById("badge-net")!;
const elLog = document.getElementById("log-feed")!;
const elKnob = document.getElementById("rotary-knob")!;
const elKnobNum = document.getElementById("knob-num")!;
const elPttBtn = document.getElementById("ptt-btn")!;
const elPttLabel = document.getElementById("ptt-label")!;
const elTextForm = document.getElementById("text-form") as HTMLFormElement;
const elTextInput = document.getElementById("text-input") as HTMLInputElement;
const elVolSlider = document.getElementById("vol-slider") as HTMLInputElement;
const elLedTx = document.getElementById("led-tx")!;
const elLedRx = document.getElementById("led-rx")!;
const elLedAck = document.getElementById("led-ack")!;
const elScope = document.getElementById("scope") as HTMLCanvasElement;
const crtScreen = document.getElementById("crt-screen")!;

let currentChannel = 1;
let currentLanguage: "ko" | "en" = "ko";
let pttMode = false;
let isSpeaking = false;
let isRecording = false;
let ws: WebSocket | null = null;
let recorder: MediaRecorder | null = null;
let recordedChunks: BlobPart[] = [];

function appendLog(kind: "sys" | "user" | "rx" | "ack", text: string): void {
  const line = document.createElement("div");
  line.className = `log-line ${kind}`;
  line.textContent = text;
  elLog.appendChild(line);
  elLog.scrollTop = elLog.scrollHeight;
}

function applyChannelUI(ch: ChannelInfo): void {
  currentChannel = ch.number;
  elCallsign.textContent = ch.callsign;
  elRole.textContent = ch.role;
  elFreq.textContent = ch.frequency_mhz;
  elAvatarImg.src = ch.avatar_asset;
  elKnobNum.textContent = String(ch.number).padStart(2, "0");
  elKnob.style.transform = `rotate(${(ch.number - 1) * 48 - 48}deg)`;
  crtScreen.style.setProperty("--phosphor", ch.accent_color || "#5bff94");

  document.querySelectorAll<HTMLButtonElement>(".ch-btn").forEach((btn) => {
    btn.classList.toggle("active", Number(btn.dataset.channel) === ch.number);
  });
}

function applyLanguageUI(lang: "ko" | "en"): void {
  currentLanguage = lang;
  elBadgeLang.textContent = `LANG: ${lang.toUpperCase()}`;
  document.querySelectorAll<HTMLButtonElement>("[data-lang]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.lang === lang);
  });
}

function applyModeUI(isPtt: boolean): void {
  pttMode = isPtt;
  elBadgeMode.textContent = isPtt ? "PTT" : "HANDS-FREE";
  elPttLabel.textContent = isPtt ? "HOLD TO TRANSMIT (PTT)" : "TAP TO TALK / STOP";
  document.getElementById("mode-ptt")?.classList.toggle("active", isPtt);
  document.getElementById("mode-hf")?.classList.toggle("active", !isPtt);
}

function setSpeaking(active: boolean, badgeText = "RECEIVING"): void {
  isSpeaking = active;
  elAvatarFrame.classList.toggle("speaking", active);
  elLedRx.classList.toggle("on-green", active);
  elAvatarBadge.textContent = active ? badgeText : "STANDBY";
}

function applyFullState(state: TransceiverState): void {
  if (state.active_channel) applyChannelUI(state.active_channel);
  if (state.language) applyLanguageUI(state.language);
  applyModeUI(Boolean(state.ptt_mode));
  if (state.tailscale?.running) {
    elBadgeNet.textContent = `TS · ${state.tailscale.ipv4 ?? "ON"}`;
  } else {
    elBadgeNet.textContent = "LAN";
  }
}

async function selectChannel(num: number): Promise<void> {
  playSquelch(120);
  await fetch("/api/channel", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ channel: num }),
  });
}

async function selectLanguage(lang: "ko" | "en"): Promise<void> {
  playSquelch(65);
  await fetch("/api/language", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ language: lang }),
  });
}

async function sendTextMessage(text: string): Promise<void> {
  const trimmed = text.trim();
  if (!trimmed) return;
  playRogerBeep();
  elLedTx.classList.add("on-red");
  try {
    const resp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: trimmed, language: currentLanguage }),
    });
    if (!resp.ok) {
      appendLog("sys", `[ERR] HTTP ${resp.status}`);
    }
  } finally {
    elLedTx.classList.remove("on-red");
  }
}

async function startMicCapture(): Promise<void> {
  if (isRecording) return;
  if (!navigator.mediaDevices?.getUserMedia) {
    appendLog("sys", "[MIC] HTTPS (Tailscale) 또는 localhost에서 마이크 권한이 필요합니다.");
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    recordedChunks = [];
    recorder = new MediaRecorder(stream);
    recorder.ondataavailable = (ev) => {
      if (ev.data.size > 0) recordedChunks.push(ev.data);
    };
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(recordedChunks, { type: recorder?.mimeType || "audio/webm" });
      if (blob.size === 0) return;
      playRogerBeep();
      const form = new FormData();
      form.append("audio", blob, "ptt.webm");
      form.append("language", currentLanguage);
      form.append("auto_reply", "true");
      try {
        const res = await fetch("/api/stt", { method: "POST", body: form });
        const data = await res.json();
        if (!data.text) {
          appendLog("sys", "[STT] 음성이 인식되지 않았습니다 (런타임 미설치 시 텍스트 송신 사용 가능).");
        }
      } catch {
        appendLog("sys", "[ERR] STT 업로드 실패");
      }
    };
    recorder.start();
    isRecording = true;
    elPttBtn.classList.add("transmitting");
    elLedTx.classList.add("on-red");
    elAvatarBadge.textContent = "TRANSMITTING";
    playSquelch(80);
  } catch {
    appendLog("sys", "[MIC] 마이크 권한이 거부되었습니다.");
  }
}

function stopMicCapture(): void {
  if (!isRecording || !recorder) return;
  isRecording = false;
  elPttBtn.classList.remove("transmitting");
  elLedTx.classList.remove("on-red");
  elAvatarBadge.textContent = "STANDBY";
  if (recorder.state !== "inactive") {
    recorder.stop();
  }
}

function connectWebSocket(): void {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${location.host}/ws/transceiver`);

  ws.onmessage = async (event) => {
    let msg: { type: string; data: any };
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (msg.type === "state") {
      applyFullState(msg.data);
    } else if (msg.type === "channel_changed") {
      applyChannelUI(msg.data.channel);
      appendLog("sys", `[CH] TUNED TO ${msg.data.channel.callsign} (${msg.data.channel.frequency_mhz} MHz)`);
    } else if (msg.type === "language_changed") {
      applyLanguageUI(msg.data.language);
      appendLog("sys", `[LANG] VOICE STACK -> ${String(msg.data.language).toUpperCase()}`);
    } else if (msg.type === "ptt_changed") {
      applyModeUI(Boolean(msg.data.ptt_mode));
    } else if (msg.type === "transcript") {
      appendLog("user", `> ${msg.data.text}`);
    } else if (msg.type === "tool_event") {
      if (msg.data.phase === "pre_tool_call") {
        elLedAck.classList.add("on-amber");
        appendLog("ack", `[TOOL:${msg.data.tool_name}] ${msg.data.ack_text || "Checking..."}`);
        if (msg.data.audio_wav_b64) {
          await playBase64Wav(
            msg.data.audio_wav_b64,
            () => setSpeaking(true, "TOOL ACK"),
            () => setSpeaking(false)
          );
        }
      } else {
        elLedAck.classList.remove("on-amber");
      }
    } else if (msg.type === "assistant_reply") {
      appendLog("rx", `< ${msg.data.reply}`);
      if (msg.data.audio_wav_b64) {
        await playBase64Wav(
          msg.data.audio_wav_b64,
          () => setSpeaking(true, "ON AIR"),
          () => setSpeaking(false)
        );
      }
    }
  };

  ws.onclose = () => {
    setTimeout(connectWebSocket, 2000);
  };
}

// Retro oscilloscope animation loop
function startOscilloscope(): void {
  const ctx = elScope.getContext("2d");
  if (!ctx) return;
  let phase = 0;
  const draw = () => {
    const { width, height } = elScope;
    ctx.clearRect(0, 0, width, height);
    ctx.strokeStyle = getComputedStyle(crtScreen).getPropertyValue("--phosphor").trim() || "#5bff94";
    ctx.lineWidth = 2;
    ctx.beginPath();
    const amp = isSpeaking ? 18 : isRecording ? 14 : 2.5;
    for (let x = 0; x < width; x++) {
      const y =
        height / 2 +
        Math.sin(x * 0.08 + phase) * amp * Math.sin((x / width) * Math.PI) +
        (isSpeaking || isRecording ? (Math.random() - 0.5) * 4 : 0);
      if (x === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
    phase += isSpeaking ? 0.35 : isRecording ? 0.25 : 0.06;
    requestAnimationFrame(draw);
  };
  requestAnimationFrame(draw);
}

// Event bindings
document.querySelectorAll<HTMLButtonElement>(".ch-btn").forEach((btn) => {
  btn.addEventListener("click", () => void selectChannel(Number(btn.dataset.channel)));
});

elKnob.addEventListener("click", () => {
  const next = (currentChannel % 3) + 1;
  void selectChannel(next);
});

document.querySelectorAll<HTMLButtonElement>("[data-lang]").forEach((btn) => {
  btn.addEventListener("click", () => void selectLanguage(btn.dataset.lang as "ko" | "en"));
});

document.getElementById("mode-ptt")?.addEventListener("click", () => {
  applyModeUI(true);
  ws?.send(JSON.stringify({ type: "set_ptt", enabled: true }));
});

document.getElementById("mode-hf")?.addEventListener("click", () => {
  applyModeUI(false);
  ws?.send(JSON.stringify({ type: "set_ptt", enabled: false }));
});

elVolSlider.addEventListener("input", () => {
  setRadioVolume(Number(elVolSlider.value) / 100);
});

elPttBtn.addEventListener("pointerdown", () => {
  if (pttMode) {
    void startMicCapture();
  } else if (isRecording) {
    stopMicCapture();
  } else {
    void startMicCapture();
  }
});

elPttBtn.addEventListener("pointerup", () => {
  if (pttMode) stopMicCapture();
});

elPttBtn.addEventListener("pointerleave", () => {
  if (pttMode && isRecording) stopMicCapture();
});

elTextForm.addEventListener("submit", (ev) => {
  ev.preventDefault();
  const val = elTextInput.value;
  elTextInput.value = "";
  void sendTextMessage(val);
});

if ("serviceWorker" in navigator) {
  void navigator.serviceWorker.register("/sw.js").catch(() => {});
}

connectWebSocket();
startOscilloscope();
