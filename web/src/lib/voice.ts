// Browser voice: mic → AudioWorklet (16 kHz int16 frames) → socket, and NACH's WAV replies → speakers.
// Also measures loudness both ways, so the Living Core can move with whoever is talking.

export const voiceSupported = () => typeof window !== "undefined" && window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;

class VoiceIO {
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private out: AnalyserNode | null = null;
  private queue: AudioBufferSourceNode[] = [];
  private next = 0;
  private mic = 0;
  private buf = new Float32Array(512);
  onIdle: (() => void) | null = null;

  get active() { return !!this.ctx; }

  async start(sendFrame: (frame: ArrayBuffer) => void): Promise<void> {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    this.ctx = new AudioContext();
    await this.ctx.audioWorklet.addModule(`${import.meta.env.BASE_URL}voice-worklet.js`);
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, "pcm16k");
    this.node.port.onmessage = (m: MessageEvent<ArrayBuffer>) => {
      const s = new Int16Array(m.data);
      let sum = 0;
      for (let i = 0; i < s.length; i++) sum += s[i] * s[i];
      this.mic = Math.min(1, Math.sqrt(sum / s.length) / 6000);
      sendFrame(m.data);
    };
    src.connect(this.node);
    this.out = this.ctx.createAnalyser();
    this.out.fftSize = 512;
    this.out.connect(this.ctx.destination);
  }

  stop(): void {
    this.stopPlayback();
    this.stream?.getTracks().forEach((t) => t.stop());
    this.node?.disconnect();
    void this.ctx?.close();
    this.ctx = this.stream = this.node = this.out = null;
    this.mic = 0;
  }

  async play(wav: ArrayBuffer): Promise<void> {
    if (!this.ctx || !this.out) return;
    const audio = await this.ctx.decodeAudioData(wav.slice(0));
    const src = this.ctx.createBufferSource();
    src.buffer = audio;
    src.connect(this.out);
    const at = Math.max(this.ctx.currentTime + 0.02, this.next);
    src.start(at);
    this.next = at + audio.duration;
    this.queue.push(src);
    src.onended = () => {
      this.queue = this.queue.filter((x) => x !== src);
      if (!this.queue.length) this.onIdle?.();
    };
  }

  stopPlayback(): void {
    for (const s of this.queue) { try { s.stop(); } catch { /* already stopped */ } }
    this.queue = [];
    this.next = 0;
  }

  /** 0..1 loudness: NACH speaking (output) or the user (mic), whichever is louder. Cheap; called per frame. */
  level(): number {
    let outLevel = 0;
    if (this.out && this.queue.length) {
      this.out.getFloatTimeDomainData(this.buf);
      let sum = 0;
      for (let i = 0; i < this.buf.length; i++) sum += this.buf[i] * this.buf[i];
      outLevel = Math.min(1, Math.sqrt(sum / this.buf.length) * 4);
    }
    this.mic *= 0.92;
    return Math.max(outLevel, this.mic);
  }
}

export const voiceIO = new VoiceIO();
