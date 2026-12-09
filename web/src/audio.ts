/**
 * Subtle modern mobile call audio feedback (soft chimes) and WAV playback.
 */

let audioCtx: AudioContext | null = null;
let speakerEnabled = true;

function getCtx(): AudioContext {
  if (!audioCtx) {
    audioCtx = new AudioContext();
  }
  if (audioCtx.state === "suspended") {
    void audioCtx.resume();
  }
  return audioCtx;
}

export function setSpeakerEnabled(enabled: boolean): void {
  speakerEnabled = enabled;
}

export function playSoftChime(freqA = 587.33, freqB = 880.0): void {
  if (!speakerEnabled) return;
  try {
    const ctx = getCtx();
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(freqA, now);
    osc.frequency.exponentialRampToValueAtTime(freqB, now + 0.08);
    gain.gain.setValueAtTime(0.08, now);
    gain.gain.exponentialRampToValueAtTime(0.0008, now + 0.16);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.17);
  } catch {
    // Ignore autoplay guard until user interacts
  }
}

export function playEndTone(): void {
  playSoftChime(523.25, 349.23);
}

export async function playBase64Wav(
  b64: string,
  onStart?: () => void,
  onEnd?: () => void
): Promise<void> {
  if (!b64 || !speakerEnabled) return;
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  const blob = new Blob([bytes], { type: "audio/wav" });
  const url = URL.createObjectURL(blob);
  const audio = new Audio(url);
  audio.volume = 0.92;
  onStart?.();
  try {
    await audio.play();
    await new Promise<void>((resolve) => {
      audio.onended = () => resolve();
      audio.onerror = () => resolve();
    });
  } catch {
    // Autoplay blocked
  } finally {
    URL.revokeObjectURL(url);
    onEnd?.();
  }
}
