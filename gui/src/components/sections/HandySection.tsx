import React, { useCallback, useEffect, useState } from "react";
import { Cpu, Download, RefreshCw, Trash2 } from "lucide-react";
import { Button } from "../ui/Button";
import {
  type ModelsAvailable,
  handyHealth,
  modelsAvailable,
  modelsLoad,
  modelsStatus,
  modelsUnload,
} from "@/lib/api/handyApi";

/**
 * Bridge dei settings di Handy: stato dei modelli in VRAM, load/unload,
 * voci disponibili per l'engine attivo. La scelta del MODELLO (download,
 * engine switch) resta nella GUI di Handy, che possiede i settings; qui si
 * governa cio' che serve durante l'uso: carico/scarico e verifica.
 */
export const HandySection: React.FC = () => {
  const [reachable, setReachable] = useState<boolean | null>(null);
  const [available, setAvailable] = useState<ModelsAvailable | null>(null);
  const [status, setStatus] = useState<any>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const ok = await handyHealth();
    setReachable(ok);
    if (!ok) return;
    try {
      setAvailable(await modelsAvailable());
      setStatus(await modelsStatus());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
  }, [refresh]);

  const act = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label);
    setError(null);
    try {
      await fn();
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="max-w-3xl w-full mx-auto space-y-5">
      <div>
        <h1 className="text-xl font-semibold mb-2">Handy — modelli STT/TTS</h1>
        <p className="text-sm text-text/60">
          Stato dei modelli in VRAM e voci disponibili. Per scaricare modelli o
          cambiare engine usa la GUI di Handy (sezione Modelli): questi
          settings sono di proprietà di Handy.
        </p>
      </div>

      {reachable === false && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-400">
          Handy non raggiungibile su :8720 — avvialo dalla sezione Componenti.
        </div>
      )}

      {/* Stato VRAM */}
      <div className="rounded-lg border border-mid-gray/20 p-4 space-y-3">
        <div className="flex items-center gap-2">
          <Cpu width={16} height={16} className="text-logo-primary" />
          <h2 className="text-sm font-medium">Modelli in VRAM</h2>
          <Button
            variant="secondary"
            size="sm"
            className="ms-auto"
            onClick={() => act("refresh", refresh)}
            disabled={busy !== null || !reachable}
          >
            <RefreshCw
              width={13}
              height={13}
              className={busy === "refresh" ? "animate-spin" : ""}
            />
          </Button>
        </div>

        <div className="grid grid-cols-2 gap-3 text-sm">
          <div className="rounded border border-mid-gray/20 p-3">
            <p className="text-xs text-text/50 mb-1">Speech-to-Text</p>
            <p className="font-medium">
              {status?.stt?.loaded
                ? (status?.stt?.current_model ?? "caricato")
                : "non caricato"}
            </p>
          </div>
          <div className="rounded border border-mid-gray/20 p-3">
            <p className="text-xs text-text/50 mb-1">Text-to-Speech</p>
            <p className="font-medium">
              {status?.tts?.loaded
                ? (status?.tts?.current_model ?? "caricato")
                : "non caricato"}
            </p>
            <p className="text-xs text-text/40">
              selezionato: {status?.tts?.selected_model ?? "?"}
            </p>
          </div>
        </div>
        {typeof status?.idle_seconds === "number" && (
          <p className="text-xs text-text/50">
            Inattivi da {status.idle_seconds}s (auto-unload a{" "}
            {status.idle_unload_seconds ?? 900}s).
          </p>
        )}

        <div className="flex gap-2">
          <Button
            size="sm"
            onClick={() => act("load", () => modelsLoad({ tts: true }))}
            disabled={busy !== null || !reachable}
          >
            <span className="flex items-center gap-1.5">
              <Download width={13} height={13} />
              {busy === "load" ? "Caricamento..." : "Carica modelli"}
            </span>
          </Button>
          <Button
            variant="danger-ghost"
            size="sm"
            onClick={() => act("unload", () => modelsUnload("all"))}
            disabled={busy !== null || !reachable}
          >
            <span className="flex items-center gap-1.5">
              <Trash2 width={13} height={13} />
              Scarica tutto
            </span>
          </Button>
        </div>
      </div>

      {/* Voci dell'engine attivo */}
      <div className="rounded-lg border border-mid-gray/20 p-4 space-y-2">
        <h2 className="text-sm font-medium">
          Voci disponibili{" "}
          <span className="text-text/50 font-normal">
            (engine {available?.tts?.engine ?? "?"}, modello{" "}
            {available?.tts?.selected_model ?? "?"})
          </span>
        </h2>
        {available?.tts?.voices?.length ? (
          <div className="flex flex-wrap gap-1.5">
            {available.tts.voices.map((v) => (
              <span
                key={v.voice}
                className="text-xs px-2 py-0.5 rounded-full bg-mid-gray/15"
                title={v.language}
              >
                {v.voice}{" "}
                <span className="text-text/40">({v.lang})</span>
              </span>
            ))}
          </div>
        ) : (
          <p className="text-sm text-text/50">
            Nessuna voce (engine chatterbox senza voci clonate? Vedi sezione
            Voci).
          </p>
        )}
      </div>

      {error && <p className="text-sm text-red-400">{error}</p>}
    </div>
  );
};
