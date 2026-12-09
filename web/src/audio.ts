/**
 * Full-Duplex Hands-Free Voice Engine:
 * 1. Continuous WebAudio VAD with adaptive noise floor + 300ms pre-roll buffer
 * 2. Instant Barge-In (speaking immediately interrupts AI playback)
 * 3. Direct 16kHz PCM WAV encoding in-browser (zero MediaRecorder/WebM lag)
 * 4. Gapless queued AudioBuffer playback with live AnalyserNode for 60fps lip-sync
 */

const TARGET_SAMPLE_RATE = 16000;

function downsampleTo16k(input: Float32Array, inputRate: number): Int16Array {
  if (inputRate === TARGET_SAMPLE_RATE) {
    const out = new Int16Array(input.length);
    for (let i = 0; i < input.length; i++) {
      const s = Math.max(-1, Math.min(1, input[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }
  const ratio = inputRate / TARGET_SAMPLE_RATE;
  const newLen = Math.max(1, Math.floor(input.length / ratio));
  const out = new Int16Array(newLen);
  for (let i = 0; i < newLen; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    let count = 0;
    for (let j = start; j < end; j++) {
      sum += input[j];
      count++;
    }
    const sample = count > 0 ? sum / count : 0;
    const clamped = Math.max(-1, Math.min(1, sample));
    out[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
  }
  return out;
}

function encodeWav16k(pcm16: Int16Array): Blob {
  const buffer = new ArrayBuffer(44 + pcm16.length * 2);
  const view = new DataView(buffer);
  const writeStr = (offset: number, str: string) => {
    for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + pcm16.length * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, TARGET_SAMPLE_RATE, true);
  view.setUint32(28, TARGET_SAMPLE_RATE * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, pcm16.length * 2, true);
  let pos = 44;
  for (let i = 0; i < pcm16.length; i++) {
    view.setInt16(pos, pcm16[i], true);
    pos += 2;
  }
  return new Blob([buffer], { type: "audio/wav" });
}

export interface FullDuplexCallbacks {
  onSpeechStart: () => void;
  onSpeechEnd: (wavBlob: Blob) => void;
  onBargeIn: () => void;
  onPlaybackStart: () => void;
  onPlaybackEnd: () => void;
  onError: (msg: string) => void;
}

export class FullDuplexAudioEngine {
  private ctx: AudioContext | null = null;
  private outAnalyser: AnalyserNode | null = null;
  private outData: Uint8Array<ArrayBuffer> = new Uint8Array(new ArrayBuffer(256));
  private outGain: GainNode | null = null;

  private micStream: MediaStream | null = null;
  private micProcessor: ScriptProcessorNode | null = null;
  private micSource: MediaStreamAudioSourceNode | null = null;

  private speakerEnabled = true;
  private muted = false;
  private running = false;
  private activeSource: AudioBufferSourceNode | null = null;
  private playQueue: AudioBuffer[] = [];
  private isPlaying = false;

  // VAD state
  private inLevel = 0;
  private noiseFloor = 0.008;
  private speaking = false;
  private speechFrames = 0;
  private silenceMs = 0;
  private preRoll: Float32Array[] = [];
  private utteranceChunks: Float32Array[] = [];
  private callbacks: FullDuplexCallbacks;

  constructor(callbacks: FullDuplexCallbacks) {
    this.callbacks = callbacks;
  }

  private ensureContext(): AudioContext {
    if (!this.ctx) {
      this.ctx = new AudioContext();
      this.outAnalyser = this.ctx.createAnalyser();
      this.outAnalyser.fftSize = 512;
      this.outAnalyser.smoothingTimeConstant = 0.55;
      this.outData = new Uint8Array(new ArrayBuffer(this.outAnalyser.frequencyBinCount));

      this.outGain = this.ctx.createGain();
      this.outGain.gain.value = this.speakerEnabled ? 0.95 : 0;
      this.outGain.connect(this.outAnalyser);
      this.outAnalyser.connect(this.ctx.destination);
    }
    if (this.ctx.state === "suspended") {
      void this.ctx.resume();
    }
    return this.ctx;
  }

  get isActive(): boolean {
    return this.running;
  }

  get isSpeakingOutput(): boolean {
    return this.isPlaying;
  }

  setSpeakerEnabled(enabled: boolean): void {
    this.speakerEnabled = enabled;
    if (this.outGain) {
      this.outGain.gain.value = enabled ? 0.95 : 0;
    }
  }

  setMuted(muted: boolean): void {
    this.muted = muted;
    if (muted && this.speaking) {
      this.speaking = false;
      this.utteranceChunks = [];
    }
  }

  getOutputLevel(): number {
    if (!this.isPlaying || !this.outAnalyser) return 0;
    this.outAnalyser.getByteTimeDomainData(this.outData);
    let sum = 0;
    for (let i = 0; i < this.outData.length; i++) {
      const v = (this.outData[i] - 128) / 128;
      sum += v * v;
    }
    return Math.min(1, Math.sqrt(sum / this.outData.length) * 3.2);
  }

  getInputLevel(): number {
    return this.muted ? 0 : Math.min(1, this.inLevel * 6);
  }

  playSoftChime(freqA = 587.33, freqB = 880.0): void {
    if (!this.speakerEnabled) return;
    try {
      const ctx = this.ensureContext();
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freqA, now);
      osc.frequency.exponentialRampToValueAtTime(freqB, now + 0.07);
      gain.gain.setValueAtTime(0.06, now);
      gain.gain.exponentialRampToValueAtTime(0.0008, now + 0.14);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.15);
    } catch {
      // ignore
    }
  }

  async startHandsFree(): Promise<boolean> {
    if (this.running) return true;
    if (!navigator.mediaDevices?.getUserMedia) {
      this.callbacks.onError("HTTPS (Tailscale) 또는 localhost에서 마이크를 사용할 수 있습니다.");
      return false;
    }
    try {
      const ctx = this.ensureContext();
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
      this.micStream = stream;
      this.micSource = ctx.createMediaStreamSource(stream);
      // 2048 samples @ 48kHz ~= 42ms frame
      const proc = ctx.createScriptProcessor(2048, 1, 1);
      this.micProcessor = proc;

      proc.onaudioprocess = (ev) => {
        if (!this.running || this.muted) {
          this.inLevel = 0;
          return;
        }
        const input = ev.inputBuffer.getChannelData(0);
        const frameCopy = new Float32Array(input.length);
        frameCopy.set(input);

        let sum = 0;
        for (let i = 0; i < input.length; i++) sum += input[i] * input[i];
        const rms = Math.sqrt(sum / input.length);
        this.inLevel = rms;
        const frameMs = (input.length / ctx.sampleRate) * 1000;

        // Maintain ~300ms pre-roll buffer
        this.preRoll.push(frameCopy);
        if (this.preRoll.length > 8) this.preRoll.shift();

        // Slightly higher threshold while AI audio is playing to avoid echo false triggers
        const baseThresh = Math.max(0.018, this.noiseFloor * 2.8);
        const thresh = this.isPlaying ? Math.max(0.042, baseThresh * 1.9) : baseThresh;

        if (rms > thresh) {
          this.speechFrames++;
          this.silenceMs = 0;
          if (!this.speaking && this.speechFrames >= 2) {
            this.speaking = true;
            this.utteranceChunks = [...this.preRoll];
            if (this.isPlaying) {
              this.interruptPlayback();
              this.callbacks.onBargeIn();
            }
            this.callbacks.onSpeechStart();
          } else if (this.speaking) {
            this.utteranceChunks.push(frameCopy);
          }
        } else {
          this.speechFrames = 0;
          // Slowly adapt ambient noise floor when silent
          if (!this.speaking && !this.isPlaying) {
            this.noiseFloor = this.noiseFloor * 0.96 + rms * 0.04;
          }
          if (this.speaking) {
            this.utteranceChunks.push(frameCopy);
            this.silenceMs += frameMs;
            // End-of-turn after 550ms silence (or max 18s continuous utterance)
            const totalSamples = this.utteranceChunks.reduce((acc, c) => acc + c.length, 0);
            const totalSec = totalSamples / ctx.sampleRate;
            if (this.silenceMs >= 550 || totalSec >= 18) {
              this.speaking = false;
              this.silenceMs = 0;
              const merged = new Float32Array(totalSamples);
              let offset = 0;
              for (const chunk of this.utteranceChunks) {
                merged.set(chunk, offset);
                offset += chunk.length;
              }
              this.utteranceChunks = [];
              // Ignore ultra-short clicks (< 220ms)
              if (totalSec >= 0.22) {
                const pcm16 = downsampleTo16k(merged, ctx.sampleRate);
                const wav = encodeWav16k(pcm16);
                this.callbacks.onSpeechEnd(wav);
              }
            }
          }
        }
      };

      // Connect processor to a muted sink so onaudioprocess fires without mic feedback
      const zeroGain = ctx.createGain();
      zeroGain.gain.value = 0;
      this.micSource.connect(proc);
      proc.connect(zeroGain);
      zeroGain.connect(ctx.destination);

      this.running = true;
      this.playSoftChime(587, 880);
      return true;
    } catch {
      this.callbacks.onError("마이크 권한이 필요합니다.");
      return false;
    }
  }

  stopHandsFree(): void {
    this.running = false;
    this.speaking = false;
    this.utteranceChunks = [];
    this.preRoll = [];
    this.micProcessor?.disconnect();
    this.micSource?.disconnect();
    this.micStream?.getTracks().forEach((t) => t.stop());
    this.micProcessor = null;
    this.micSource = null;
    this.micStream = null;
    this.interruptPlayback();
  }

  interruptPlayback(): void {
    this.playQueue = [];
    if (this.activeSource) {
      try {
        this.activeSource.onended = null;
        this.activeSource.stop();
      } catch {
        // ignore
      }
      this.activeSource = null;
    }
    if (this.isPlaying) {
      this.isPlaying = false;
      this.callbacks.onPlaybackEnd();
    }
  }

  async enqueueBase64Wav(b64: string): Promise<void> {
    if (!b64) return;
    const ctx = this.ensureContext();
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    try {
      const audioBuf = await ctx.decodeAudioData(bytes.buffer.slice(0));
      this.playQueue.push(audioBuf);
      if (!this.isPlaying) {
        this.drainQueue();
      }
    } catch {
      // ignore malformed chunk
    }
  }

  private drainQueue(): void {
    const next = this.playQueue.shift();
    if (!next || !this.ctx || !this.outGain) {
      if (this.isPlaying) {
        this.isPlaying = false;
        this.callbacks.onPlaybackEnd();
      }
      return;
    }
    if (!this.isPlaying) {
      this.isPlaying = true;
      this.callbacks.onPlaybackStart();
    }
    const src = this.ctx.createBufferSource();
    src.buffer = next;
    src.connect(this.outGain);
    this.activeSource = src;
    src.onended = () => {
      if (this.activeSource === src) {
        this.activeSource = null;
        this.drainQueue();
      }
    };
    src.start();
  }
}
