import "./styles.css";
import { playBase64Wav, playEndTone, playSoftChime, setSpeakerEnabled } from "./audio";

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
  tailscale?: {
    running: boolean;
    ipv4?: string | null;
  };
}

const elShell = document.getElementById("call-shell")!;
const elStage = document.getElementById("call-stage")!;
const elAvatarStage = document.getElementById("avatar-stage")!;
const elAvatarImg = document.getElementById("avatar-img") as HTMLImageElement;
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

const contactOrder = ["aria", "dev", "dj"];
let currentContactId = "aria";
let currentLanguage: "ko" | "en" = "ko";
let isMuted = false;
let isSpeakerOn = true;
let isRecording = false;
let callStartedAt = Date.now() / 1000;
let ws: WebSocket | null = null;
let recorder: MediaRecorder | null = null;
let recordedChunks: BlobPart[] = [];

function setCaption(text: string, isAck = false): void {
  elCaptionText.textContent = text;
  elCaptionBox.classList.toggle("ack", isAck);
}

function setSpeaking(active: boolean, label = "Speaking"): void {
  elAvatarStage.classList.toggle("speaking", active);
  elCallStatus.textContent = active ? label : isRecording ? "Listening…" : "Connected";
}

function applyContactUI(contact: ContactInfo): void {
  currentContactId = contact.id;
  elCallerName.textContent = contact.name;
  elCallerSubtitle.textContent = contact.subtitle;
  elAvatarImg.src = contact.avatar_asset;
  elShell.style.setProperty("--accent", contact.accent_color || "#34d399");
  elShell.style.setProperty("--glow", contact.glow_color || "rgba(52, 211, 153, 0.28)");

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
  if (state.call_started_at) callStartedAt = state.call_started_at;
  elNetLabel.textContent = state.tailscale?.running ? `Tailscale` : "LAN";
}

async function selectContact(contactId: string): Promise<void> {
  if (contactId === currentContactId) return;
  playSoftChime(520, 680);
  await fetch("/api/contact", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ contact: contactId }),
  });
}

async function selectLanguage(lang: "ko" | "en"): Promise<void> {
  playSoftChime(640, 760);
  await fetch("/api/language", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ language: lang }),
  });
}

async function sendTextMessage(text: string): Promise<void> {
  const trimmed = text.trim();
  if (!trimmed) return;
  setCaption(`나: ${trimmed}`);
  elCallStatus.textContent = "Thinking…";
  const resp = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: trimmed, language: currentLanguage }),
  });
  if (!resp.ok) {
    setCaption(`오류 (HTTP ${resp.status})`);
    elCallStatus.textContent = "Connected";
  }
}

async function startMicCapture(): Promise<void> {
  if (isRecording || isMuted) return;
  if (!navigator.mediaDevices?.getUserMedia) {
    setCaption("HTTPS (Tailscale) 또는 localhost에서 마이크를 사용할 수 있습니다.");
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
      elCallStatus.textContent = "Thinking…";
      const form = new FormData();
      form.append("audio", blob, "call.webm");
      form.append("language", currentLanguage);
      form.append("auto_reply", "true");
      try {
        const res = await fetch("/api/stt", { method: "POST", body: form });
        const data = await res.json();
        if (!data.text) {
          setCaption("음성이 인식되지 않았어요. 다시 말씀하시거나 Text 버튼을 눌러 입력해 주세요.");
          elCallStatus.textContent = "Connected";
        }
      } catch {
        setCaption("음성 전송에 실패했습니다.");
        elCallStatus.textContent = "Connected";
      }
    };
    recorder.start();
    isRecording = true;
    btnTalk.classList.add("listening");
    elAvatarStage.classList.add("listening");
    elCallStatus.textContent = "Listening…";
    playSoftChime(660, 880);
  } catch {
    setCaption("마이크 권한이 필요합니다.");
  }
}

function stopMicCapture(): void {
  if (!isRecording || !recorder) return;
  isRecording = false;
  btnTalk.classList.remove("listening");
  elAvatarStage.classList.remove("listening");
  elCallStatus.textContent = "Connected";
  if (recorder.state !== "inactive") {
    recorder.stop();
  }
}

function connectWebSocket(): void {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${location.host}/ws/call`);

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
      if (msg.data.call_started_at) callStartedAt = msg.data.call_started_at;
      setCaption("새 통화를 시작합니다.");
    } else if (msg.type === "language_changed") {
      applyLanguageUI(msg.data.language);
      setCaption(`음성 언어: ${msg.data.language === "ko" ? "한국어 (KO)" : "English (EN)"}`);
    } else if (msg.type === "transcript") {
      setCaption(`나: ${msg.data.text}`);
    } else if (msg.type === "tool_event") {
      if (msg.data.phase === "pre_tool_call") {
        setCaption(msg.data.ack_text || "확인해 볼게요…", true);
        if (msg.data.audio_wav_b64) {
          await playBase64Wav(
            msg.data.audio_wav_b64,
            () => setSpeaking(true, "Checking…"),
            () => setSpeaking(false)
          );
        }
      }
    } else if (msg.type === "assistant_reply") {
      setCaption(msg.data.reply);
      if (msg.data.audio_wav_b64) {
        await playBase64Wav(
          msg.data.audio_wav_b64,
          () => setSpeaking(true, "Speaking"),
          () => setSpeaking(false)
        );
      } else {
        setSpeaking(false);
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

// UI Event Listeners
document.querySelectorAll<HTMLButtonElement>(".contact-pill").forEach((pill) => {
  pill.addEventListener("click", () => {
    if (pill.dataset.contact) void selectContact(pill.dataset.contact);
  });
});

document.querySelectorAll<HTMLButtonElement>("[data-lang]").forEach((btn) => {
  btn.addEventListener("click", () => void selectLanguage(btn.dataset.lang as "ko" | "en"));
});

btnTalk.addEventListener("click", () => {
  if (isRecording) stopMicCapture();
  else void startMicCapture();
});

btnMute.addEventListener("click", () => {
  isMuted = !isMuted;
  btnMute.classList.toggle("muted", isMuted);
  if (isMuted && isRecording) stopMicCapture();
  ws?.send(JSON.stringify({ type: "set_muted", muted: isMuted }));
});

btnSpeaker.addEventListener("click", () => {
  isSpeakerOn = !isSpeakerOn;
  btnSpeaker.classList.toggle("active", isSpeakerOn);
  setSpeakerEnabled(isSpeakerOn);
});

btnKeyboard.addEventListener("click", () => {
  const hidden = elTextDrawer.classList.toggle("hidden");
  btnKeyboard.classList.toggle("active", !hidden);
  if (!hidden) elTextInput.focus();
});

btnEnd.addEventListener("click", async () => {
  if (isRecording) stopMicCapture();
  playEndTone();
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
