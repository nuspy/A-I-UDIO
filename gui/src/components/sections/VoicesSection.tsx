import React, { useCallback, useEffect, useRef, useState } from "react";
import { Circle, Mic, Square, Trash2, Upload } from "lucide-react";
import { AudioPlayer } from "../ui/AudioPlayer";
import Badge from "../ui/Badge";
import { Button } from "../ui/Button";
import { Input } from "../ui/Input";
import { Textarea } from "../ui/Textarea";
import { encodeWav } from "@/lib/wavEncode";
import {
  type ClonedVoice,
  cloneVoice,
  deleteClonedVoice,
  handyHealth,
  listClonedVoices,
  ttsTest,
  wavUrlFromBase64,
} from "@/lib/api/handyApi";

const MIN_SECONDS = 5;
const MAX_SECONDS = 15;
const NAME_RE = /^[a-zA-Z0-9_-]+$/;
type VoiceFormat = "wav" | "mp3" | "flac" | "ogg";

/* ------------------------------------------------------------------------ *
 *  Registratore: stessa pipeline della sezione Voci di Handy (Web Audio ->
 *  PCM -> WAV 16 bit), perché /voices/clone non accetta webm/opus.
 * ------------------------------------------------------------------------ */
const VoiceRecorder: React.FC<{
  disabled: boolean;
  onRecorded: (wav: Blob) => void;
}> = ({ disabled, onRecorded }) => {
  const [recording, setRecording] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const streamRef = useRef<MediaStream | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const chunksRef = useRef<Float32Array[]>([]);
  const startedAtRef = useRef(0);
  const rafRef = useRef<number>();
  const recordingRef = useRef(false);

  const cleanup = () => {
    recordingRef.current = false;
    if (rafRef.current) cancelAnimationFrame(rafRef.current);
    rafRef.current = undefined;
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    ctxRef.current?.close().catch(() => {});
    ctxRef.current = null;
  };

  useEffect(() => cleanup, []);

  const start = async () => {
    setError(null);
    chunksRef.current = [];
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false },
      });
      streamRef.current = stream;
      const ctx = new AudioContext();
      ctxRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 2048;
      source.connect(analyser);
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      source.connect(processor);
      processor.connect(ctx.destination);
      processor.onaudioprocess = (e) => {
        if (!recordingRef.current) return;
        chunksRef.current.push(new Float32Array(e.inputBuffer.getChannelData(0)));
      };

      recordingRef.current = true;
      startedAtRef.current = performance.now();
      setRecording(true);
      setElapsed(0);

      const buf = new Float32Array(analyser.fftSize);
      const tick = () => {
        if (!recordingRef.current) return;
        const secs = (performance.now() - startedAtRef.current) / 1000;
        setElapsed(secs);
        analyser.getFloatTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
        setLevel(Math.min(1, Math.sqrt(sum / buf.length) * 4));
        if (secs >= MAX_SECONDS) {
          stop();
          return;
        }
        rafRef.current = requestAnimationFrame(tick);
      };
      rafRef.current = requestAnimationFrame(tick);
    } catch (e) {
      cleanup();
      setError(e instanceof Error ? e.message : "Accesso al microfono fallito.");
    }
  };

  const stop = () => {
    const sampleRate = ctxRef.current?.sampleRate ?? 48000;
    cleanup();
    setRecording(false);
    setLevel(0);
    const total = chunksRef.current.reduce((n, c) => n + c.length, 0);
    if (total / sampleRate < MIN_SECONDS) {
      setError(`Registrazione troppo corta: servono almeno ${MIN_SECONDS} secondi.`);
      return;
    }
    const samples = new Float32Array(total);
    let offset = 0;
    for (const c of chunksRef.current) {
      samples.set(c, offset);
      offset += c.length;
    }
    chunksRef.current = [];
    onRecorded(encodeWav(samples, sampleRate));
  };

  const canStop = elapsed >= MIN_SECONDS;

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-3">
        {!recording ? (
          <Button variant="primary-soft" size="sm" onClick={start} disabled={disabled}>
            <span className="flex items-center gap-1.5">
              <Circle width={12} height={12} fill="currentColor" className="text-red-500" />
              Avvia registrazione
            </span>
          </Button>
        ) : (
          <Button
            variant="danger"
            size="sm"
            onClick={stop}
            disabled={!canStop}
            title={canStop ? undefined : `Continua a parlare: minimo ${MIN_SECONDS}s`}
          >
            <span className="flex items-center gap-1.5">
              <Square width={12} height={12} fill="currentColor" />
              Stop
            </span>
          </Button>
        )}
        {recording && (
          <span className="text-sm tabular-nums text-text/70">
            {elapsed.toFixed(1)}s / {MAX_SECONDS}s
          </span>
        )}
      </div>
      {recording && (
        <div className="h-2 w-full rounded bg-mid-gray/20 overflow-hidden">
          <div
            className="h-full bg-logo-primary transition-[width] duration-75"
            style={{ width: `${Math.round(level * 100)}%` }}
          />
        </div>
      )}
      <p className="text-xs text-text/50">
        Parla in modo naturale per {MIN_SECONDS}-{MAX_SECONDS} secondi in un
        ambiente silenzioso.
      </p>
      {error && <p className="text-xs text-red-400">{error}</p>}
    </div>
  );
};

/* ------------------------------------------------------------------------ */

export const VoicesSection: React.FC = () => {
  const [reachable, setReachable] = useState<boolean | null>(null);
  const [voices, setVoices] = useState<ClonedVoice[]>([]);
  const [newName, setNewName] = useState("");
  const [mode, setMode] = useState<"record" | "upload">("record");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sampleText, setSampleText] = useState(
    "Ciao! Questa è un'anteprima della mia voce clonata.",
  );
  const fileRef = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    const ok = await handyHealth();
    setReachable(ok);
    if (!ok) return;
    try {
      setVoices(await listClonedVoices());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const nameValid = NAME_RE.test(newName);

  const save = async (blob: Blob, format: VoiceFormat) => {
    if (!nameValid) {
      setError("Nome non valido: usa lettere, numeri, - e _.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await cloneVoice(newName, blob, format);
      setNewName("");
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const onFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const ext = file.name.split(".").pop()?.toLowerCase() as VoiceFormat;
    if (!["wav", "mp3", "flac", "ogg"].includes(ext)) {
      setError("Formato non supportato: usa WAV, MP3, FLAC o OGG.");
      return;
    }
    save(file, ext);
  };

  const remove = async (name: string) => {
    if (!window.confirm(`Eliminare la voce clonata "${name}"?`)) return;
    try {
      await deleteClonedVoice(name);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="max-w-3xl w-full mx-auto space-y-6">
      <div>
        <h1 className="text-xl font-semibold mb-2">Voci clonate</h1>
        <p className="text-sm text-text/60">
          Gestione dei campioni per il voice cloning Chatterbox di Handy —
          identica alla sezione Voci di Handy, ma da qui. Le voci clonate sono
          assegnabili alle identità (sezione Identità).
        </p>
      </div>

      {reachable === false && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-400">
          Handy non raggiungibile su :8720 — avvialo dalla sezione Componenti.
        </div>
      )}

      {/* Nuova voce */}
      <div className="rounded-lg border border-mid-gray/20 p-4 space-y-3">
        <h2 className="text-sm font-medium text-text/60">Nuova voce</h2>
        <Input
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          placeholder="Nome voce (lettere, numeri, - e _)"
          disabled={saving}
        />
        {newName && !nameValid && (
          <p className="text-xs text-red-400">
            Usa solo lettere, numeri, trattini e underscore.
          </p>
        )}
        <div className="flex gap-2 border-b border-mid-gray/30">
          {(
            [
              ["record", Mic, "Registra"],
              ["upload", Upload, "Carica file"],
            ] as const
          ).map(([m, Icon, label]) => (
            <button
              key={m}
              type="button"
              onClick={() => setMode(m)}
              className={`flex items-center gap-1.5 px-3 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
                mode === m
                  ? "border-logo-primary text-logo-primary"
                  : "border-transparent text-text/60 hover:text-text"
              }`}
            >
              <Icon width={14} height={14} />
              {label}
            </button>
          ))}
        </div>
        {mode === "record" ? (
          <VoiceRecorder
            disabled={saving || !nameValid || !reachable}
            onRecorded={(wav) => save(wav, "wav")}
          />
        ) : (
          <div className="space-y-2">
            <input
              ref={fileRef}
              type="file"
              accept=".wav,.mp3,.flac,.ogg"
              className="hidden"
              onChange={onFile}
            />
            <Button
              variant="secondary"
              size="sm"
              onClick={() => fileRef.current?.click()}
              disabled={saving || !nameValid || !reachable}
            >
              <span className="flex items-center gap-1.5">
                <Upload width={14} height={14} />
                Scegli file audio
              </span>
            </Button>
            <p className="text-xs text-text/50">
              WAV, MP3, FLAC o OGG con 5-15 secondi di parlato pulito.
            </p>
          </div>
        )}
        {saving && <p className="text-xs text-text/50">Salvataggio in corso...</p>}
      </div>

      {/* Testo di prova */}
      <div className="space-y-1">
        <h2 className="text-sm font-medium text-text/60">Testo di prova</h2>
        <Textarea
          value={sampleText}
          onChange={(e) => setSampleText(e.target.value)}
          rows={2}
        />
      </div>

      {/* Lista */}
      <div className="space-y-3">
        <h2 className="text-sm font-medium text-text/60">Le tue voci clonate</h2>
        {voices.length === 0 ? (
          <p className="text-sm text-text/50">Nessuna voce clonata. Creane una qui sopra.</p>
        ) : (
          voices.map((v) => (
            <div key={v.name} className="rounded-lg border border-mid-gray/20 p-3 space-y-2">
              <div className="flex items-center gap-2">
                <span className="font-medium text-sm truncate">{v.name}</span>
                <Badge variant="secondary">{v.format}</Badge>
                <span className="text-xs text-text/40 ms-auto tabular-nums">
                  {v.size_bytes >= 1024 * 1024
                    ? `${(v.size_bytes / 1024 / 1024).toFixed(1)} MB`
                    : `${Math.max(1, Math.round(v.size_bytes / 1024))} KB`}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <AudioPlayer
                  className="flex-1"
                  onLoadRequest={async () => {
                    try {
                      const res = await ttsTest(sampleText, { voice: v.name });
                      return wavUrlFromBase64(res.audio_b64);
                    } catch (e) {
                      setError(e instanceof Error ? e.message : String(e));
                      return null;
                    }
                  }}
                />
                <Button
                  variant="danger-ghost"
                  size="sm"
                  onClick={() => remove(v.name)}
                  aria-label="Elimina voce"
                >
                  <Trash2 width={14} height={14} />
                </Button>
              </div>
            </div>
          ))
        )}
      </div>

      {error && <p className="text-sm text-red-400">{error}</p>}
    </div>
  );
};
