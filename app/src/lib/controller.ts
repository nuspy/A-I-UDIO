/**
 * Orchestrazione del turno vocale lato app.
 *
 * - HOLD: si bufferizza l'audio mentre il pulsante è premuto; al rilascio si
 *   invia tutto + {end} (il backend finalizza). Una pausa mentre parli NON
 *   chiude il turno: chiude il rilascio.
 * - CONTINUO (drag-up): si fa partire subito un turno "continuous" e si
 *   streamma dal vivo; il backend chiude da solo sulla pausa (come Shift+F1).
 */
import { GatewayClient, type TurnMode } from "./gateway";
import { MicCapture, AudioPlayer } from "./audio";
import { useChat } from "@/store/chat";
import type { AppSettings } from "./settings";

export class VoiceController {
  private gw: GatewayClient | null = null;
  private mic = new MicCapture();
  private player = new AudioPlayer();
  private settings: AppSettings;

  private buffer: ArrayBuffer[] = [];
  private mode: TurnMode | null = null; // null = non ancora deciso (hold in attesa)
  private capturing = false;
  private assistantId: string | null = null;

  constructor(settings: AppSettings) {
    this.settings = settings;
  }

  updateSettings(s: AppSettings) {
    this.settings = s;
  }

  private async ensureConnected(): Promise<void> {
    if (this.gw?.connected) return;
    this.gw = new GatewayClient(this.settings.gatewayUrl, this.settings.token);
    this.gw.setHandlers({
      onStatus: (s) => useChat.getState().setConnected(s === "ready"),
      onTranscript: (text) => {
        if (text) useChat.getState().addUser(text);
        useChat.getState().setPhase("reasoning");
      },
      onReply: (chunk) => {
        const st = useChat.getState();
        if (!this.assistantId) this.assistantId = st.startAssistant();
        st.appendAssistant(this.assistantId, chunk);
        st.setPhase("speaking");
      },
      onAudio: (pcm, rate) => this.player.enqueue(pcm, rate),
      onDone: () => {
        const st = useChat.getState();
        if (this.assistantId) st.finishAssistant(this.assistantId);
        this.assistantId = null;
        st.setPhase("idle");
        this.player.reset();
      },
      onError: (m) => {
        useChat.getState().setPhase("idle");
        import("sonner").then(({ toast }) => toast.error(m));
      },
    });
    await this.gw.connect();
  }

  /** pulsante premuto: inizia a catturare (mode ancora indeciso = hold). */
  async onPressStart(): Promise<void> {
    try {
      await this.ensureConnected();
    } catch (e: any) {
      import("sonner").then(({ toast }) => toast.error("Connessione fallita"));
      return;
    }
    this.buffer = [];
    this.mode = null;
    this.assistantId = null;
    this.capturing = true;
    useChat.getState().setPhase("listening");
    await this.mic.start((pcm) => {
      if (this.mode === "continuous") {
        this.gw?.sendAudio(pcm); // streaming dal vivo
      } else {
        this.buffer.push(pcm); // hold: bufferizza
      }
    });
  }

  /** dito trascinato in alto oltre soglia: passa a modalità continua. */
  lockContinuous(): void {
    if (this.mode === "continuous" || !this.capturing) return;
    this.mode = "continuous";
    this.gw?.startTurn("continuous", this.settings.lang, this.settings.voice, 16000);
    // flush del buffer accumulato finora
    for (const b of this.buffer) this.gw?.sendAudio(b);
    this.buffer = [];
  }

  /** pulsante rilasciato. */
  async onPressEnd(): Promise<void> {
    if (!this.capturing) return;
    if (this.mode === "continuous") {
      // continuo: NON si chiude col rilascio; il backend chiude sulla pausa.
      // Si continua a catturare finché arriva 'done', poi stop.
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
    // In continuo l'utente ha già rilasciato; aspettiamo che il backend
    // finalizzi (done) e poi fermiamo il microfono.
    const stop = async () => { await this.mic.stop(); this.capturing = false; };
    const unsub = useChat.subscribe((s, prev) => {
      if (prev.phase !== "idle" && s.phase === "idle") { unsub(); stop(); }
    });
    // sicurezza: stop comunque dopo 90s
    setTimeout(() => { if (this.capturing) { unsub(); stop(); } }, 90000);
  }

  async cancel(): Promise<void> {
    await this.mic.stop();
    this.capturing = false;
    this.buffer = [];
    useChat.getState().setPhase("idle");
  }
}
