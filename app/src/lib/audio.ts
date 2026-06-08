/**
 * Cattura microfono (PCM16 mono 16 kHz, in streaming) e riproduzione dei
 * segmenti audio TTS che arrivano dal gateway. Usa la Web Audio API (funziona
 * nella WebView Capacitor con permesso microfono).
 */

const STT_RATE = 16000;

function floatToPcm16(float32: Float32Array): ArrayBuffer {
  const out = new Int16Array(float32.length);
  for (let i = 0; i < float32.length; i++) {
    const s = Math.max(-1, Math.min(1, float32[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out.buffer;
}

export class MicCapture {
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: ScriptProcessorNode | null = null;
  private source: MediaStreamAudioSourceNode | null = null;

  /** Avvia la cattura; `onChunk` riceve PCM16 LE mono @16kHz. */
  async start(onChunk: (pcm16: ArrayBuffer) => void): Promise<void> {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    // AudioContext a 16 kHz: il sorgente mic viene ricampionato dal contesto.
    this.ctx = new AudioContext({ sampleRate: STT_RATE });
    this.source = this.ctx.createMediaStreamSource(this.stream);
    this.node = this.ctx.createScriptProcessor(4096, 1, 1);
    this.node.onaudioprocess = (e) => {
      const data = e.inputBuffer.getChannelData(0);
      onChunk(floatToPcm16(data));
    };
    this.source.connect(this.node);
    this.node.connect(this.ctx.destination); // necessario perché onaudioprocess parta
  }

  async stop(): Promise<void> {
    try { this.node?.disconnect(); } catch {}
    try { this.source?.disconnect(); } catch {}
    try { this.stream?.getTracks().forEach((t) => t.stop()); } catch {}
    try { await this.ctx?.close(); } catch {}
    this.node = null; this.source = null; this.stream = null; this.ctx = null;
  }
}

/** Riproduce in coda i segmenti PCM16 ricevuti dal gateway (24 kHz Kokoro). */
export class AudioPlayer {
  private ctx: AudioContext | null = null;
  private nextStart = 0;
  private sources = new Set<AudioBufferSourceNode>();

  // Margine di sicurezza (s) per il primo chunk / dopo un underrun: evita
  // glitch quando i frame arrivano con jitter di rete (streaming continuo).
  private static readonly LEAD = 0.12;

  enqueue(pcm16: ArrayBuffer, sampleRate: number): void {
    if (!this.ctx) this.ctx = new AudioContext();
    const ctx = this.ctx;
    if (ctx.state === "suspended") void ctx.resume();
    const i16 = new Int16Array(pcm16);
    if (i16.length === 0) return;
    const f32 = new Float32Array(i16.length);
    for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768;
    const buf = ctx.createBuffer(1, f32.length, sampleRate);
    buf.copyToChannel(f32, 0);
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.connect(ctx.destination);
    const now = ctx.currentTime;
    // Se siamo rimasti senza audio (nextStart nel passato), riparti con un
    // piccolo lead; altrimenti accoda esattamente dopo l'ultimo (gapless).
    if (this.nextStart < now) this.nextStart = now + AudioPlayer.LEAD;
    src.start(this.nextStart);
    this.nextStart += buf.duration;
    this.sources.add(src);
    src.onended = () => this.sources.delete(src);
  }

  /** Interrompe subito tutto l'audio in riproduzione/coda (barge-in). */
  stop(): void {
    for (const s of this.sources) {
      try { s.stop(); } catch { /* già fermato */ }
    }
    this.sources.clear();
    this.nextStart = 0;
  }

  reset(): void {
    this.nextStart = 0;
  }
}
