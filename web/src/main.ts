import "./styles.css";
import { FullDuplexAudioEngine } from "./audio";
import { LiveAvatarRenderer } from "./avatar";

interface ContactInfo {
  id: string;
  index: number;
  name: string;
  subtitle: string;
  language: "ko" | "en";
  avatar_asset: string;
  accent_color: string;
  glow_color: string;
}

interface CallSnapshot {
  active_contact: ContactInfo;
  contacts: ContactInfo[];
  language: "ko" | "en";
  muted: boolean;
  call_started_at: number;
  active_turn_id?: number;
  tailscale?: {
    running: boolean;
    ipv4?: string | null;
  };
}

const elShell = document.getElementById("call-shell")!;
const elStage = document.getElementById("call-stage")!;
const elAvatarStage = document.getElementById("avatar-stage")!;
const elAvatarCanvas = document.getElementById("avatar-canvas") as HTMLCanvasElement;
const elAvatarVideo = document.getElementById("avatar-video") as HTMLVideoElement;
const elCallerName = document.getElementById("caller-name")!;
const elCallerSubtitle = document.getElementById("caller-subtitle")!;
const elCallStatus = document.getElementById("call-status")!;
const elCallTimer = document.getElementById("call-timer")!;
const elNetLabel = document.getElementById("net-label")!;
const elCaptionBox = document.getElementById("caption-box")!;
const elCaptionText = document.getElementById("caption-text")!;
const elTextDrawer = document.getElementById("text-drawer") as HTMLFormElement;
const elTextInput = document.getElementById("text-input") as HTMLInputElement;
const btnMute = document.getElementById("btn-mute")!;
const btnKeyboard = document.getElementById("btn-keyboard")!;
const btnTalk = document.getElementById("btn-talk")!;
const btnSpeaker = document.getElementById("btn-speaker")!;
const btnEnd = document.getElementById("btn-end")!;

const contactOrder = ["aria", "dev"];
let currentContactId = "aria";
let currentLanguage: "ko" | "en" = "ko";
let isMuted = false;
let isSpeakerOn = true;
let callStartedAt = Date.now() / 1000;
let activeTurnId = 0;
let ws: WebSocket | null = null;
let avatarPc: RTCPeerConnection | null = null;

async function connectPhotorealAvatarIfLive(): Promise<void> {
  if (avatarPc) return;
  try {
    const statusResp = await fetch("/api/avatar/status");
    if (!statusResp.ok) return;
    const st = await statusResp.json();
    if (!st.live) return;

    const pc = new RTCPeerConnection({
      iceServers: [{ urls: "stun:stun.l.google.com:19302" }],
    });
    avatarPc = pc;
    pc.addTransceiver("video", { direction: "recvonly" });
    pc.addTransceiver("audio", { direction: "recvonly" });

    pc.ontrack = (ev) => {
      if (ev.streams[0]) {
        elAvatarVideo.srcObject = ev.streams[0];
        elAvatarVideo.classList.remove("hidden");
      }
    };
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "failed" || pc.connectionState === "closed" || pc.connectionState === "disconnected") {
        elAvatarVideo.classList.add("hidden");
        avatarPc = null;
      }
    };

    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await new Promise<void>((resolve) => {
      if (pc.iceGatheringState === "complete") return resolve();
      const onState = () => {
        if (pc.iceGatheringState === "complete") {
          pc.removeEventListener("icegatheringstatechange", onState);
          resolve();
        }
      };
      pc.addEventListener("icegatheringstatechange", onState);
      setTimeout(resolve, 1200);
    });

    const resp = await fetch("/api/avatar/offer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sdp: pc.localDescription?.sdp,
        type: pc.localDescription?.type,
      }),
    });
    if (!resp.ok) {
      pc.close();
      avatarPc = null;
      return;
    }
    const answer = await resp.json();
    await pc.setRemoteDescription(answer);
  } catch {
    avatarPc = null;
  }
}

function setCaption(text: string, isAck = false): void {
  elCaptionText.textContent = text;
  elCaptionBox.classList.toggle("ack", isAck);
}

const audioEngine = new FullDuplexAudioEngine({
  onSpeechStart: () => {
    elAvatarStage.classList.add("listening");
    elAvatarStage.classList.remove("speaking");
    avatar.setMood("listening");
    elCallStatus.textContent = "Listening…";
  },
  onSpeechEnd: async (wavBlob: Blob) => {
    elAvatarStage.classList.remove("listening");
    avatar.setMood("thinking");
    elCallStatus.textContent = "Thinking…";
    const form = new FormData();
    form.append("audio", wavBlob, "utterance.wav");
    form.append("language", currentLanguage);
    form.append("auto_reply", "true");
    try {
      const res = await fetch("/api/stt", { method: "POST", body: form });
      const data = await res.json();
      if (!data.text) {
        avatar.setMood("idle");
        elCallStatus.textContent = "Live · Hands-Free";
      }
    } catch {
      avatar.setMood("idle");
      setCaption("음성 전송에 실패했습니다.");
      elCallStatus.textContent = "Live · Hands-Free";
    }
  },
  onBargeIn: () => {
    ws?.send(JSON.stringify({ type: "interrupt" }));
  },
  onPlaybackStart: () => {
    elAvatarStage.classList.add("speaking");
    elAvatarStage.classList.remove("listening");
    avatar.setMood("speaking");
    elCallStatus.textContent = "Speaking";
  },
  onPlaybackEnd: () => {
    elAvatarStage.classList.remove("speaking");
    avatar.setMood("idle");
    elCallStatus.textContent = audioEngine.isActive ? "Live · Hands-Free" : "Connected";
  },
  onError: (msg: string) => {
    setCaption(msg);
  },
});

const avatar = new LiveAvatarRenderer(
  elAvatarCanvas,
  () => audioEngine.getOutputLevel(),
  () => audioEngine.getInputLevel()
);
avatar.start();

function applyContactUI(contact: ContactInfo): void {
  currentContactId = contact.id;
  elCallerName.textContent = contact.name;
  elCallerSubtitle.textContent = contact.subtitle;
  elShell.style.setProperty("--accent", contact.accent_color || "#34d399");
  elShell.style.setProperty("--glow", contact.glow_color || "rgba(52, 211, 153, 0.28)");
  avatar.setContact(contact.id, contact.accent_color || "#34d399");

  document.querySelectorAll<HTMLButtonElement>(".contact-pill").forEach((pill) => {
    pill.classList.toggle("active", pill.dataset.contact === contact.id);
  });
}

function applyLanguageUI(lang: "ko" | "en"): void {
  currentLanguage = lang;
  document.querySelectorAll<HTMLButtonElement>("[data-lang]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.lang === lang);
  });
}

function applyFullState(state: CallSnapshot): void {
  if (state.active_contact) applyContactUI(state.active_contact);
  if (state.language) applyLanguageUI(state.language);
  isMuted = Boolean(state.muted);
  btnMute.classList.toggle("muted", isMuted);
  audioEngine.setMuted(isMuted);
  if (state.call_started_at) callStartedAt = state.call_started_at;
  if (typeof state.active_turn_id === "number") activeTurnId = state.active_turn_id;
  elNetLabel.textContent = state.tailscale?.running ? "Tailscale" : "LAN";
}

async function selectContact(contactId: string): Promise<void> {
  if (contactId === currentContactId) return;
  audioEngine.interruptPlayback();
  audioEngine.playSoftChime(520, 680);
  await fetch("/api/contact", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ contact: contactId }),
  });
}

async function selectLanguage(lang: "ko" | "en"): Promise<void> {
  audioEngine.playSoftChime(640, 760);
  await fetch("/api/language", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ language: lang }),
  });
}

async function sendTextMessage(text: string): Promise<void> {
  const trimmed = text.trim();
  if (!trimmed) return;
  audioEngine.interruptPlayback();
  setCaption(`나: ${trimmed}`);
  avatar.setMood("thinking");
  elCallStatus.textContent = "Thinking…";
  const resp = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: trimmed, language: currentLanguage }),
  });
  if (!resp.ok) {
    setCaption(`오류 (HTTP ${resp.status})`);
    avatar.setMood("idle");
    elCallStatus.textContent = audioEngine.isActive ? "Live · Hands-Free" : "Connected";
  }
}

function connectWebSocket(): void {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${location.host}/ws/face`);

  ws.onmessage = async (event) => {
    let msg: { type: string; data: any };
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (msg.type === "state") {
      applyFullState(msg.data);
    } else if (msg.type === "contact_changed") {
      applyContactUI(msg.data.contact);
      if (msg.data.call_started_at) callStartedAt = msg.data.call_started_at;
      setCaption(`${msg.data.contact.name}님과 통화가 연결되었습니다.`);
    } else if (msg.type === "call_reset") {
      audioEngine.interruptPlayback();
      if (msg.data.call_started_at) callStartedAt = msg.data.call_started_at;
      setCaption("새 통화를 시작합니다.");
    } else if (msg.type === "interrupted") {
      if (typeof msg.data?.turn_id === "number") activeTurnId = msg.data.turn_id;
      audioEngine.interruptPlayback();
    } else if (msg.type === "language_changed") {
      applyLanguageUI(msg.data.language);
      setCaption(`음성 언어: ${msg.data.language === "ko" ? "한국어 (KO)" : "English (EN)"}`);
    } else if (msg.type === "transcript") {
      if (typeof msg.data?.turn_id === "number") activeTurnId = msg.data.turn_id;
      setCaption(`나: ${msg.data.text}`);
    } else if (msg.type === "tool_event") {
      if (msg.data.phase === "pre_tool_call") {
        setCaption(msg.data.ack_text || "확인해 볼게요…", true);
        if (msg.data.audio_wav_b64) {
          await audioEngine.enqueueBase64Wav(msg.data.audio_wav_b64);
        }
      }
    } else if (msg.type === "assistant_audio_chunk") {
      // Ignore stale chunks from interrupted turns
      if (typeof msg.data?.turn_id === "number" && msg.data.turn_id < activeTurnId) {
        return;
      }
      if (typeof msg.data?.turn_id === "number") activeTurnId = msg.data.turn_id;
      setCaption(msg.data.full_text || msg.data.text || "");
      if (msg.data.audio_wav_b64) {
        await audioEngine.enqueueBase64Wav(msg.data.audio_wav_b64);
      }
    }
  };

  ws.onclose = () => {
    setTimeout(connectWebSocket, 2000);
  };
}

// Live Call Timer
setInterval(() => {
  const sec = Math.max(0, Math.floor(Date.now() / 1000 - callStartedAt));
  const mm = String(Math.floor(sec / 60)).padStart(2, "0");
  const ss = String(sec % 60).padStart(2, "0");
  elCallTimer.textContent = `${mm}:${ss}`;
}, 1000);

// Touch swipe left/right to switch contacts
let touchStartX = 0;
elStage.addEventListener("touchstart", (e) => {
  touchStartX = e.changedTouches[0].clientX;
});
elStage.addEventListener("touchend", (e) => {
  const dx = e.changedTouches[0].clientX - touchStartX;
  if (Math.abs(dx) < 55) return;
  const idx = contactOrder.indexOf(currentContactId);
  const nextIdx = dx < 0 ? (idx + 1) % contactOrder.length : (idx - 1 + contactOrder.length) % contactOrder.length;
  void selectContact(contactOrder[nextIdx]);
});

document.querySelectorAll<HTMLButtonElement>(".contact-pill").forEach((pill) => {
  pill.addEventListener("click", () => {
    if (pill.dataset.contact) void selectContact(pill.dataset.contact);
  });
});

document.querySelectorAll<HTMLButtonElement>("[data-lang]").forEach((btn) => {
  btn.addEventListener("click", () => void selectLanguage(btn.dataset.lang as "ko" | "en"));
});

// Single toggle for continuous Full-Duplex Hands-Free mode (no per-turn button press!)
btnTalk.addEventListener("click", async () => {
  if (audioEngine.isActive) {
    audioEngine.stopHandsFree();
    btnTalk.classList.remove("listening");
    elCallStatus.textContent = "Paused";
    setCaption("핸즈프리 일시정지됨 · 다시 눌러 대화를 재개하세요");
  } else {
    const ok = await audioEngine.startHandsFree();
    if (ok) {
      btnTalk.classList.add("listening");
      elCallStatus.textContent = "Live · Hands-Free";
      setCaption("편하게 말씀하세요 — 말하면 자동으로 인식하고 중간에 끼어들 수도 있어요");
    }
  }
});

btnMute.addEventListener("click", () => {
  isMuted = !isMuted;
  btnMute.classList.toggle("muted", isMuted);
  audioEngine.setMuted(isMuted);
  ws?.send(JSON.stringify({ type: "set_muted", muted: isMuted }));
});

btnSpeaker.addEventListener("click", () => {
  isSpeakerOn = !isSpeakerOn;
  btnSpeaker.classList.toggle("active", isSpeakerOn);
  audioEngine.setSpeakerEnabled(isSpeakerOn);
});

btnKeyboard.addEventListener("click", () => {
  const hidden = elTextDrawer.classList.toggle("hidden");
  btnKeyboard.classList.toggle("active", !hidden);
  if (!hidden) elTextInput.focus();
});

btnEnd.addEventListener("click", async () => {
  audioEngine.stopHandsFree();
  btnTalk.classList.remove("listening");
  audioEngine.playSoftChime(523, 349);
  elCallStatus.textContent = "Connected";
  await fetch("/api/call/reset", { method: "POST" });
});

elTextDrawer.addEventListener("submit", (ev) => {
  ev.preventDefault();
  const value = elTextInput.value;
  elTextInput.value = "";
  void sendTextMessage(value);
});

if ("serviceWorker" in navigator) {
  void navigator.serviceWorker.register("/sw.js").catch(() => {});
}

connectWebSocket();
void connectPhotorealAvatarIfLive();
setInterval(() => void connectPhotorealAvatarIfLive(), 8000);
