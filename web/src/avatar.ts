/**
 * Expressive 60fps audio-reactive portrait avatar renderer (Aria & Dev).
 * Drives real-time lip-sync from live TTS audio amplitude, natural eye blinking,
 * idle breathing, listening head tilt, and thinking gaze.
 */

export type AvatarMood = "idle" | "listening" | "thinking" | "speaking";

export interface AvatarConfig {
  id: string;
  accent: string;
}

export class LiveAvatarRenderer {
  private canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D;
  private rafId = 0;
  private contactId = "aria";
  private accent = "#34d399";
  private mood: AvatarMood = "idle";
  private mouthTarget = 0;
  private mouthOpen = 0;
  private mouthWidth = 0;
  private nextBlinkAt = performance.now() + 2600;
  private blinkProgress = 0;
  private getOutputLevel: () => number;
  private getInputLevel: () => number;

  constructor(
    canvas: HTMLCanvasElement,
    getOutputLevel: () => number,
    getInputLevel: () => number
  ) {
    this.canvas = canvas;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("2D context unavailable");
    this.ctx = context;
    this.getOutputLevel = getOutputLevel;
    this.getInputLevel = getInputLevel;
  }

  setContact(id: string, accent: string): void {
    this.contactId = id;
    this.accent = accent || "#34d399";
  }

  setMood(mood: AvatarMood): void {
    this.mood = mood;
  }

  start(): void {
    if (this.rafId) return;
    const loop = (now: number) => {
      this.draw(now);
      this.rafId = requestAnimationFrame(loop);
    };
    this.rafId = requestAnimationFrame(loop);
  }

  stop(): void {
    if (this.rafId) {
      cancelAnimationFrame(this.rafId);
      this.rafId = 0;
    }
  }

  private draw(now: number): void {
    const ctx = this.ctx;
    const w = this.canvas.width;
    const h = this.canvas.height;
    const cx = w / 2;
    const cy = h / 2;
    const t = now / 1000;

    // Blink timing
    if (now >= this.nextBlinkAt) {
      this.blinkProgress += 0.22;
      if (this.blinkProgress >= Math.PI) {
        this.blinkProgress = 0;
        this.nextBlinkAt = now + 2400 + Math.random() * 3400;
      }
    }
    const blinkAmount = Math.sin(this.blinkProgress);

    // Lip-sync level from playing TTS audio
    const outLevel = this.mood === "speaking" ? this.getOutputLevel() : 0;
    const inLevel = this.mood === "listening" ? this.getInputLevel() : 0;
    this.mouthTarget = Math.min(1, outLevel * 2.6);
    this.mouthOpen += (this.mouthTarget - this.mouthOpen) * 0.35;
    this.mouthWidth += ((0.4 + Math.sin(t * 14) * 0.15 * this.mouthOpen) - this.mouthWidth) * 0.25;

    ctx.clearRect(0, 0, w, h);

    const isDev = this.contactId === "dev";
    const bgGrad = ctx.createRadialGradient(cx, cy * 0.85, 24, cx, cy, w * 0.65);
    if (isDev) {
      bgGrad.addColorStop(0, "#1e3a5f");
      bgGrad.addColorStop(0.6, "#0f172a");
      bgGrad.addColorStop(1, "#060911");
    } else {
      bgGrad.addColorStop(0, "#124e44");
      bgGrad.addColorStop(0.6, "#0c1f24");
      bgGrad.addColorStop(1, "#060b0f");
    }
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, w, h);

    // Soft reactive aura behind head
    const auraR = 96 + (outLevel * 26 + inLevel * 18) + Math.sin(t * 2.2) * 4;
    const aura = ctx.createRadialGradient(cx, cy, 42, cx, cy, auraR);
    aura.addColorStop(0, `${this.accent}44`);
    aura.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = aura;
    ctx.beginPath();
    ctx.arc(cx, cy, auraR, 0, Math.PI * 2);
    ctx.fill();

    // Subtle breathing + head sway + listening tilt
    const breatheY = Math.sin(t * 1.9) * 3.2;
    const swayX = Math.sin(t * 0.9) * 2.5;
    const tilt =
      this.mood === "listening"
        ? 0.045 + inLevel * 0.03
        : this.mood === "thinking"
          ? -0.04
          : Math.sin(t * 0.7) * 0.018;

    ctx.save();
    ctx.translate(cx + swayX, cy + 16 + breatheY);
    ctx.rotate(tilt);

    // Shoulders / collar
    ctx.fillStyle = isDev ? "#1e293b" : "#15292d";
    ctx.beginPath();
    ctx.ellipse(0, 118, 86, 54, 0, Math.PI, Math.PI * 2);
    ctx.fill();

    // Accent collar trim
    ctx.strokeStyle = `${this.accent}88`;
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.arc(0, 74, 30, 0.15 * Math.PI, 0.85 * Math.PI);
    ctx.stroke();

    // Back hair (Aria has longer flowing hair, Dev has clean short hair)
    ctx.fillStyle = isDev ? "#172033" : "#18242b";
    if (!isDev) {
      ctx.beginPath();
      ctx.ellipse(0, 12, 74, 88, 0, 0, Math.PI * 2);
      ctx.fill();
    }

    // Neck
    ctx.fillStyle = isDev ? "#e5bfa6" : "#f1cbb5";
    ctx.fillRect(-16, 48, 32, 34);

    // Face contour
    const skinGrad = ctx.createLinearGradient(0, -68, 0, 62);
    skinGrad.addColorStop(0, isDev ? "#f3d1ba" : "#fae0ce");
    skinGrad.addColorStop(1, isDev ? "#e0b599" : "#ecc1a8");
    ctx.fillStyle = skinGrad;
    ctx.beginPath();
    ctx.ellipse(0, -4, 56, 65, 0, 0, Math.PI * 2);
    ctx.fill();

    // Soft cheek blush
    ctx.fillStyle = isDev ? "rgba(235, 130, 120, 0.16)" : "rgba(255, 138, 154, 0.25)";
    ctx.beginPath();
    ctx.ellipse(-30, 12, 13, 7, 0, 0, Math.PI * 2);
    ctx.ellipse(30, 12, 13, 7, 0, 0, Math.PI * 2);
    ctx.fill();

    // Front hair / bangs
    ctx.fillStyle = isDev ? "#151e30" : "#16232b";
    ctx.beginPath();
    ctx.arc(0, -14, 60, Math.PI * 0.98, Math.PI * 2.02);
    ctx.quadraticCurveTo(38, -22, 14, -36);
    ctx.quadraticCurveTo(-8, -18, -32, -32);
    ctx.quadraticCurveTo(-50, -20, -60, -12);
    ctx.closePath();
    ctx.fill();

    // Hair highlight sheen
    ctx.strokeStyle = `${this.accent}55`;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.arc(0, -24, 44, Math.PI * 1.18, Math.PI * 1.72);
    ctx.stroke();

    // Gaze offset
    const gazeX = this.mood === "thinking" ? 4.5 : Math.sin(t * 0.6) * 1.5;
    const gazeY = this.mood === "thinking" ? -3.5 : 0;

    // Eyes
    const eyeY = -6;
    const eyeScaleY = Math.max(0.08, 1 - blinkAmount * 0.95);
    for (const side of [-1, 1]) {
      const ex = side * 22;

      // Eyebrow
      ctx.strokeStyle = isDev ? "#22304a" : "#22363d";
      ctx.lineWidth = 2.6;
      ctx.lineCap = "round";
      ctx.beginPath();
      const browLift = this.mood === "listening" ? -2.5 : this.mouthOpen * 2;
      ctx.moveTo(ex - 11, eyeY - 17 - browLift);
      ctx.quadraticCurveTo(ex, eyeY - 21 - browLift, ex + 11, eyeY - 16 - browLift);
      ctx.stroke();

      ctx.save();
      ctx.translate(ex, eyeY);
      ctx.scale(1, eyeScaleY);

      // Sclera
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.ellipse(0, 0, 11, 9.5, 0, 0, Math.PI * 2);
      ctx.fill();

      // Iris
      ctx.fillStyle = isDev ? "#2563eb" : "#0d9488";
      ctx.beginPath();
      ctx.arc(gazeX, gazeY, 6.2, 0, Math.PI * 2);
      ctx.fill();

      // Pupil
      ctx.fillStyle = "#0b1120";
      ctx.beginPath();
      ctx.arc(gazeX, gazeY, 3.2, 0, Math.PI * 2);
      ctx.fill();

      // Catchlight sparkle
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(gazeX - 2.2, gazeY - 2.2, 1.8, 0, Math.PI * 2);
      ctx.fill();

      // Upper lash line
      ctx.strokeStyle = "#111827";
      ctx.lineWidth = 2.4;
      ctx.beginPath();
      ctx.arc(0, 1, 11, Math.PI * 1.1, Math.PI * 1.9);
      ctx.stroke();

      ctx.restore();
    }

    // Sleek glasses for Dev
    if (isDev) {
      ctx.strokeStyle = "rgba(191, 219, 254, 0.85)";
      ctx.lineWidth = 2.2;
      ctx.strokeRect(-36, eyeY - 11, 28, 21);
      ctx.strokeRect(8, eyeY - 11, 28, 21);
      ctx.beginPath();
      ctx.moveTo(-8, eyeY - 2);
      ctx.lineTo(8, eyeY - 2);
      ctx.stroke();
    }

    // Subtle nose
    ctx.strokeStyle = "rgba(148, 100, 80, 0.45)";
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    ctx.moveTo(0, 4);
    ctx.quadraticCurveTo(2.5, 11, -1, 14);
    ctx.stroke();

    // Real-time audio-driven lip-sync mouth
    const mouthY = 30;
    const openPx = this.mouthOpen * 16;
    if (openPx < 1.8) {
      // Natural warm smile at rest
      ctx.strokeStyle = "#8a4242";
      ctx.lineWidth = 2.6;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(-12, mouthY);
      ctx.quadraticCurveTo(0, mouthY + (this.mood === "listening" ? 6.5 : 4.5), 12, mouthY);
      ctx.stroke();
    } else {
      const rx = 10 + this.mouthWidth * 9;
      const ry = Math.max(3, openPx);
      // Inner mouth cavity
      ctx.fillStyle = "#5c1f28";
      ctx.beginPath();
      ctx.ellipse(0, mouthY + ry * 0.2, rx, ry, 0, 0, Math.PI * 2);
      ctx.fill();

      // Upper teeth hint
      ctx.fillStyle = "rgba(255, 255, 255, 0.9)";
      ctx.beginPath();
      ctx.ellipse(0, mouthY - ry * 0.45, rx * 0.72, Math.min(3.5, ry * 0.35), 0, 0, Math.PI);
      ctx.fill();

      // Soft tongue hint
      ctx.fillStyle = "#c95b6c";
      ctx.beginPath();
      ctx.ellipse(0, mouthY + ry * 0.65, rx * 0.55, ry * 0.35, 0, Math.PI, Math.PI * 2);
      ctx.fill();

      // Lip outline
      ctx.strokeStyle = "#94464b";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.ellipse(0, mouthY + ry * 0.2, rx, ry, 0, 0, Math.PI * 2);
      ctx.stroke();
    }

    ctx.restore();
  }
}
