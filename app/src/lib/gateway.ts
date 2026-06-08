/**
 * Client del voice gateway (vedi callbridge/voice_gateway.py).
 * Un turno per volta: auth -> ready, poi per ogni turno start -> audio ->
 * (end | pausa) -> transcript/reply/audio -> done.
 */

export type TurnMode = "hold" | "continuous";

export interface MediaMsg {
  kind: "image" | "video";
  url?: string;       // media già come URL
  token?: string;     // oppure token da servire dal media server
  port?: number;
  mime?: string;
}

export interface GatewayHandlers {
  onTranscript?: (text: string) => void;            // cosa ha detto l'utente
  onReply?: (chunk: string) => void;                // risposta di Hermes, a pezzi
  onAudio?: (pcm16: ArrayBuffer, sampleRate: number) => void; // audio risposta
  onMedia?: (m: MediaMsg) => void;                  // immagine/video generati da Hermes
  onDone?: () => void;                              // turno/sessione finiti
  onTurnDone?: () => void;                          // duplex: fine di un turno (resta in sessione)
  onInterrupt?: () => void;                         // duplex: barge-in, scarta l'audio in coda
  onSessionStarted?: () => void;                    // duplex: sessione full-duplex avviata
  onError?: (message: string) => void;
  onStatus?: (s: "connecting" | "ready" | "closed") => void;
}

export class GatewayClient {
  private ws: WebSocket | null = null;
  private readonly url: string;
  private readonly token: string;
  private handlers: GatewayHandlers = {};
  private pendingAudioRate = 24000;
  private readyResolve: (() => void) | null = null;

  constructor(url: string, token: string) {
    this.url = url;
    this.token = token;
  }

  setHandlers(h: GatewayHandlers) {
    this.handlers = h;
  }

  get connected(): boolean {
    return this.ws?.readyState === WebSocket.OPEN;
  }

  /** Apre la connessione e attende auth_ok + ready. */
  connect(): Promise<void> {
    this.handlers.onStatus?.("connecting");
    return new Promise((resolve, reject) => {
      let settled = false;
      const ws = new WebSocket(this.url);
      ws.binaryType = "arraybuffer";
      this.ws = ws;
      this.readyResolve = () => {
        if (!settled) { settled = true; resolve(); }
      };

      ws.onopen = () => ws.send(JSON.stringify({ type: "auth", token: this.token }));
      ws.onmessage = (ev) => this.onMessage(ev);
      ws.onerror = () => {
        if (!settled) { settled = true; reject(new Error("connessione fallita")); }
        this.handlers.onError?.("errore di connessione");
      };
      ws.onclose = () => {
        this.handlers.onStatus?.("closed");
        if (!settled) { settled = true; reject(new Error("connessione chiusa")); }
      };
      setTimeout(() => {
        if (!settled) { settled = true; reject(new Error("timeout connessione")); }
      }, 8000);
    });
  }

  private onMessage(ev: MessageEvent) {
    if (ev.data instanceof ArrayBuffer) {
      this.handlers.onAudio?.(ev.data, this.pendingAudioRate);
      return;
    }
    let msg: any;
    try { msg = JSON.parse(ev.data as string); } catch { return; }
    switch (msg.type) {
      case "ready":
        this.handlers.onStatus?.("ready");
        this.readyResolve?.();
        break;
      case "transcript": this.handlers.onTranscript?.(msg.text ?? ""); break;
      case "reply": this.handlers.onReply?.(msg.chunk ?? ""); break;
      case "audio_start": this.pendingAudioRate = msg.sample_rate ?? 24000; break;
      case "audio_end": break;
      case "media": this.handlers.onMedia?.(msg as MediaMsg); break;
      case "turn_done": this.handlers.onTurnDone?.(); break;
      case "interrupt": this.handlers.onInterrupt?.(); break;
      case "session_started": this.handlers.onSessionStarted?.(); break;
      case "done": this.handlers.onDone?.(); break;
      case "error": this.handlers.onError?.(msg.message ?? "errore"); break;
    }
  }

  startTurn(mode: TurnMode, lang: string, voice: string, sampleRate: number) {
    this.send({ type: "start", mode, lang, voice, sample_rate: sampleRate });
  }

  sendAudio(pcm16: ArrayBuffer) {
    if (this.connected) this.ws!.send(pcm16);
  }

  /** Invia un'immagine (base64) da allegare al prossimo messaggio per Hermes. */
  sendImage(dataB64: string, mime: string) {
    this.send({ type: "image", data: dataB64, mime });
  }

  /** Solo modalità hold: segnala fine del turno (pulsante rilasciato). */
  endTurn() {
    this.send({ type: "end" });
  }

  /** Full-duplex (auricolare/bluetooth): apre una sessione continua. */
  startDuplex(lang: string, voice: string, sampleRate: number) {
    this.send({ type: "start", duplex: true, lang, voice, sample_rate: sampleRate });
  }

  /** Full-duplex: chiude la sessione (pulsante disattivato). */
  stopDuplex() {
    this.send({ type: "stop" });
  }

  close() {
    this.send({ type: "close" });
    this.ws?.close();
    this.ws = null;
  }

  private send(obj: unknown) {
    if (this.connected) this.ws!.send(JSON.stringify(obj));
  }
}
