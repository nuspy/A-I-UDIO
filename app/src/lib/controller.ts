/**
 * Orchestrazione del turno/sessione vocale lato app.
 *
 * L'uscita audio scelta determina il comportamento:
 *  - VIVA VOCE (speaker): a turni (eco con l'altoparlante).
 *      HOLD     -> bufferizza mentre premi, invia al rilascio.
 *      DRAG-UP  -> turno "continuous" in streaming (fine su pausa lato backend).
 *  - AURICOLARE / BLUETOOTH: full-duplex (parla e ascolti insieme).
 *      Il pulsante ATTIVA/DISATTIVA la comunicazione (sessione continua).
 */
import { toast } from "sonner";
import { Camera, CameraResultType, CameraSource } from "@capacitor/camera";
import { GatewayClient, type TurnMode, type MediaMsg } from "./gateway";
import { MicCapture, AudioPlayer } from "./audio";
import { setAudioOutput, clearAudioOutput, isDuplex, type AudioOutputMode } from "./audioOutput";
import { useChat } from "@/store/chat";
import type { AppSettings } from "./settings";

export class VoiceController {
  private gw: GatewayClient | null = null;
  private mic = new MicCapture();
  private player = new AudioPlayer();
  private settings: AppSettings;

  private buffer: ArrayBuffer[] = [];
  private mode: TurnMode | null = null; // turni: null = hold in attesa
  private capturing = false;
  private duplexActive = false;
  private assistantId: string | null = null;

  constructor(settings: AppSettings) {
    this.settings = settings;
  }

  updateSettings(s: AppSettings) {
    this.settings = s;
  }

  get output(): AudioOutputMode {
    return this.settings.output;
  }

  /** Cambia l'uscita audio (routing nativo). Da chiamare prima di parlare. */
  async applyOutput(): Promise<void> {
    await setAudioOutput(this.settings.output);
  }

  private async ensureConnected(): Promise<void> {
    if (this.gw?.connected) return;
    this.gw = new GatewayClient(this.settings.gatewayUrl, this.settings.token);
    this.gw.setHandlers({
      onStatus: (s) => useChat.getState().setConnected(s === "ready"),
      onTranscript: (text) => {
        const st = useChat.getState();
        if (this.assistantId) { st.finishAssistant(this.assistantId); this.assistantId = null; }
        if (text) st.addUser(text);
        st.setPhase("reasoning");
      },
      onReply: (chunk) => {
        const st = useChat.getState();
        if (!this.assistantId) this.assistantId = st.startAssistant();
        st.appendAssistant(this.assistantId, chunk);
        st.setPhase("speaking");
      },
      onAudio: (pcm, rate) => this.player.enqueue(pcm, rate),
      onMedia: (m) => useChat.getState().addMedia("assistant", { kind: m.kind, url: this.mediaUrl(m) }),
      onTurnDone: () => {
        const st = useChat.getState();
        if (this.assistantId) { st.finishAssistant(this.assistantId); this.assistantId = null; }
        st.setPhase(this.duplexActive ? "listening" : "idle");
      },
      onInterrupt: () => {
        this.player.stop();
        const st = useChat.getState();
        if (this.assistantId) { st.finishAssistant(this.assistantId); this.assistantId = null; }
        st.setPhase("listening");
      },
      onSessionStarted: () => useChat.getState().setPhase("listening"),
      onDone: () => {
        const st = useChat.getState();
        if (this.assistantId) { st.finishAssistant(this.assistantId); this.assistantId = null; }
        this.player.reset();
        st.setPhase("idle");
      },
      onError: (m) => {
        useChat.getState().setPhase(this.duplexActive ? "listening" : "idle");
        toast.error(m);
      },
    });
    await this.gw.connect();
  }

  // ===== VIVA VOCE: a turni (hold / drag-up) =====================

  async onPressStart(): Promise<void> {
    try {
      await this.ensureConnected();
      await this.applyOutput();
    } catch {
      toast.error("Connessione fallita");
      return;
    }
    this.buffer = [];
    this.mode = null;
    this.assistantId = null;
    this.capturing = true;
    useChat.getState().setPhase("listening");
    await this.mic.start((pcm) => {
      if (this.mode === "continuous") this.gw?.sendAudio(pcm);
      else this.buffer.push(pcm);
    });
  }

  lockContinuous(): void {
    if (this.mode === "continuous" || !this.capturing) return;
    this.mode = "continuous";
    this.gw?.startTurn("continuous", this.settings.lang, this.settings.voice, 16000);
    for (const b of this.buffer) this.gw?.sendAudio(b);
    this.buffer = [];
  }

  async onPressEnd(): Promise<void> {
    if (!this.capturing) return;
    if (this.mode === "continuous") {
      await this.waitDoneThenStop();
      return;
    }
    // HOLD: invia tutto + end, poi stop cattura.
    this.gw?.startTurn("hold", this.settings.lang, this.settings.voice, 16000);
    for (const b of this.buffer) this.gw?.sendAudio(b);
    this.buffer = [];
    this.gw?.endTurn();
    await this.mic.stop();
    this.capturing = false;
  }

  private async waitDoneThenStop(): Promise<void> {
    const stop = async () => { await this.mic.stop(); this.capturing = false; };
    const unsub = useChat.subscribe((s, prev) => {
      if (prev.phase !== "idle" && s.phase === "idle") { unsub(); stop(); }
    });
    setTimeout(() => { if (this.capturing) { unsub(); stop(); } }, 90000);
  }

  // ===== AURICOLARE / BLUETOOTH: full-duplex (toggle) ============

  get isDuplexActive(): boolean {
    return this.duplexActive;
  }

  /** Attiva/disattiva la comunicazione full-duplex. Ritorna lo stato nuovo. */
  async toggleDuplex(): Promise<boolean> {
    if (this.duplexActive) {
      await this.stopDuplex();
      return false;
    }
    await this.startDuplex();
    return this.duplexActive;
  }

  private async startDuplex(): Promise<void> {
    try {
      await this.ensureConnected();
      await this.applyOutput();
    } catch {
      toast.error("Connessione fallita");
      return;
    }
    this.assistantId = null;
    this.duplexActive = true;
    useChat.getState().setPhase("listening");
    this.gw?.startDuplex(this.settings.lang, this.settings.voice, 16000);
    await this.mic.start((pcm) => this.gw?.sendAudio(pcm)); // streaming continuo
  }

  private async stopDuplex(): Promise<void> {
    this.duplexActive = false;
    this.gw?.stopDuplex();
    await this.mic.stop();
    this.player.stop();
    useChat.getState().setPhase("idle");
    await clearAudioOutput();
  }

  // ===== MEDIA (immagini/video) =================================

  private mediaHost(): string {
    try {
      return new URL(this.settings.gatewayUrl.replace(/^ws/, "http")).hostname;
    } catch {
      return "127.0.0.1";
    }
  }

  /** Costruisce l'URL scaricabile del media (dal token+porta o URL diretto). */
  mediaUrl(m: MediaMsg): string {
    if (m.url) return m.url;
    return `http://${this.mediaHost()}:${m.port ?? 8772}/media/${m.token}`;
  }

  /** Scatta/sceglie un'immagine e l'allega al prossimo messaggio per Hermes. */
  async attachImage(): Promise<void> {
    try {
      await this.ensureConnected();
    } catch {
      toast.error("Connessione fallita");
      return;
    }
    try {
      const photo = await Camera.getPhoto({
        quality: 80,
        resultType: CameraResultType.Base64,
        source: CameraSource.Prompt, // chiede: fotocamera o galleria
      });
      if (!photo.base64String) return;
      const mime = `image/${photo.format || "jpeg"}`;
      this.gw?.sendImage(photo.base64String, mime);
      useChat.getState().addMedia("user", {
        kind: "image",
        url: `data:${mime};base64,${photo.base64String}`,
      });
      toast.success("Immagine allegata — ora parla per inviarla a Hermes");
    } catch {
      /* utente ha annullato la selezione */
    }
  }

  async cancel(): Promise<void> {
    await this.mic.stop();
    this.capturing = false;
    if (this.duplexActive) { this.gw?.stopDuplex(); this.duplexActive = false; }
    this.player.stop();
    useChat.getState().setPhase("idle");
  }
}
