/**
 * Retro 90s radio sound synthesizer (squelch static burst + roger beep)
 * and WAV playback with oscilloscope level sampling.
 */

let audioCtx: AudioContext | null = null;
let volume = 0.85;

function getCtx(): AudioContext {
  if (!audioCtx) {
    audioCtx = new AudioContext();
  }
  if (audioCtx.state === "suspended") {
    void audioCtx.resume();
  }
  return audioCtx;
}

export function setRadioVolume(level: number): void {
  volume = Math.max(0, Math.min(1, level));
}

export function playSquelch(durationMs = 110): void {
  try {
    const ctx = getCtx();
    const len = Math.floor((ctx.sampleRate * durationMs) / 1000);
    const buffer = ctx.createBuffer(1, len, ctx.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < len; i++) {
      const env = Math.min(1, i / 160, (len - i) / 240);
      data[i] = (Math.random() * 2 - 1) * 0.22 * env * volume;
    }
    const src = ctx.createBufferSource();
    src.buffer = buffer;

    const filter = ctx.createBiquadFilter();
    filter.type = "bandpass";
    filter.frequency.value = 1850;
    filter.Q.value = 1.4;

    src.connect(filter);
    filter.connect(ctx.destination);
    src.start();
  } catch {
    // AudioContext blocked until user gesture
  }
}

export function playRogerBeep(): void {
  try {
    const ctx = getCtx();
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(1180, now);
    osc.frequency.setValueAtTime(920, now + 0.065);
    gain.gain.setValueAtTime(0.14 * volume, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.14);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.15);
  } catch {
    // Ignore autoplay errors
  }
}

export async function playBase64Wav(
  b64: string,
  onStart?: () => void,
  onEnd?: () => void
): Promise<void> {
  if (!b64) return;
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  const blob = new Blob([bytes], { type: "audio/wav" });
  const url = URL.createObjectURL(blob);
  const audio = new Audio(url);
  audio.volume = volume;
  onStart?.();
  try {
    await audio.play();
    await new Promise<void>((resolve) => {
      audio.onended = () => resolve();
      audio.onerror = () => resolve();
    });
  } catch {
    // Browser autoplay guard
  } finally {
    URL.revokeObjectURL(url);
    onEnd?.();
  }
}
