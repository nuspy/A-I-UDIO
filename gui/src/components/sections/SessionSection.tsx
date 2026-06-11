import React, { useState } from "react";
import { Headphones, MessageSquareText, Mic, Square, Volume2 } from "lucide-react";
import { Button } from "../ui/Button";
import { useStatusStore } from "@/stores/statusStore";
import {
  BridgeError,
  copilotToggle,
  sessionStart,
  sessionStop,
} from "@/lib/api/bridgeApi";

/** Colori della pill di fase: gli stessi dell'overlay tkinter (ptt_overlay). */
const PHASE_STYLE: Record<string, { label: string; cls: string }> = {
  idle: { label: "inattiva", cls: "bg-mid-gray/20 text-text/60" },
  listening: { label: "in ascolto", cls: "bg-blue-500/20 text-blue-400" },
  reasoning: { label: "sta pensando", cls: "bg-amber-500/20 text-amber-400" },
  speaking: { label: "sta parlando", cls: "bg-violet-500/20 text-violet-400" },
};

export const SessionSection: React.FC = () => {
  const session = useStatusStore((s) => s.session);
  const copilot = useStatusStore((s) => s.copilot);
  const bridgeReachable = useStatusStore((s) => s.bridgeReachable);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const active = session?.active ?? false;
  const phase = session?.phase ?? "idle";
  const phaseStyle = PHASE_STYLE[phase] ?? PHASE_STYLE.idle;

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      if (e instanceof BridgeError && e.status === 409) {
        setError("Una sessione è già attiva.");
      } else {
        setError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="max-w-3xl w-full mx-auto space-y-6">
      <div>
        <h1 className="text-xl font-semibold mb-2">Sessione voce</h1>
        <p className="text-sm text-text/60">
          Avvia la conversazione con l'agente come con le hotkey: half-duplex
          (Shift+F1, casse) o full-duplex (Shift+F2, cuffie con barge-in).
        </p>
      </div>

      {!bridgeReachable && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-400">
          Control server non raggiungibile: controlla il componente "main"
          nella sezione Componenti.
        </div>
      )}

      {/* Stato corrente */}
      <div className="rounded-lg border border-mid-gray/20 p-4 flex items-center gap-4">
        <span
          className={`px-3 py-1 rounded-full text-sm font-medium ${phaseStyle.cls} ${
            phase === "reasoning" || phase === "speaking" ? "animate-pulse" : ""
          }`}
        >
          {phaseStyle.label}
        </span>
        {active && (
          <span className="text-sm text-text/60">
            modalità{" "}
            {session?.mode === "full"
              ? "full-duplex (cuffie)"
              : session?.mode === "limited"
                ? "limitata (simulazione)"
                : "half-duplex (casse)"}
          </span>
        )}
        {active && (
          <Button
            variant="danger"
            size="sm"
            onClick={() => run(sessionStop)}
            disabled={busy}
            className="ms-auto"
          >
            <span className="flex items-center gap-1.5">
              <Square width={12} height={12} fill="currentColor" />
              Chiudi sessione
            </span>
          </Button>
        )}
      </div>

      {/* Avvio sessione */}
      {!active && (
        <div className="grid grid-cols-2 gap-4">
          <button
            type="button"
            onClick={() => run(() => sessionStart("half"))}
            disabled={busy || !bridgeReachable}
            className="rounded-lg border border-mid-gray/20 p-5 text-left hover:border-logo-primary transition-colors disabled:opacity-50 cursor-pointer"
          >
            <div className="flex items-center gap-2 mb-1 font-medium">
              <Volume2 width={18} height={18} className="text-logo-primary" />
              Half-duplex (casse)
            </div>
            <p className="text-xs text-text/60">
              Equivale a Shift+F1: microfono muto mentre l'agente parla,
              niente eco con le casse.
            </p>
          </button>
          <button
            type="button"
            onClick={() => run(() => sessionStart("full"))}
            disabled={busy || !bridgeReachable}
            className="rounded-lg border border-mid-gray/20 p-5 text-left hover:border-logo-primary transition-colors disabled:opacity-50 cursor-pointer"
          >
            <div className="flex items-center gap-2 mb-1 font-medium">
              <Headphones width={18} height={18} className="text-logo-primary" />
              Full-duplex (cuffie)
            </div>
            <p className="text-xs text-text/60">
              Equivale a Shift+F2: ascolto continuo, puoi interrompere
              l'agente mentre parla (barge-in).
            </p>
          </button>
        </div>
      )}

      {busy && (
        <p className="text-sm text-text/50 flex items-center gap-2">
          <Mic width={14} height={14} className="animate-pulse" />
          Operazione in corso (il primo avvio carica i modelli, anche decine
          di secondi)...
        </p>
      )}
      {error && <p className="text-sm text-red-400">{error}</p>}

      {/* Copilota */}
      <div className="rounded-lg border border-mid-gray/20 p-4 flex items-center gap-3">
        <MessageSquareText width={18} height={18} className="text-logo-primary" />
        <div className="flex-1">
          <p className="text-sm font-medium">Copilota videocall (Shift+F4)</p>
          <p className="text-xs text-text/60">
            Ascolta l'interlocutore (loopback) e suggerisce risposte; con una
            identità attiva parla anche tramite l'avatar.
          </p>
        </div>
        <span
          className={`text-xs px-2 py-0.5 rounded-full ${
            copilot?.active
              ? "bg-green-500/20 text-green-400"
              : "bg-mid-gray/20 text-text/60"
          }`}
        >
          {copilot?.active ? "attivo" : "spento"}
        </span>
        <Button
          variant={copilot?.active ? "secondary" : "primary-soft"}
          size="sm"
          onClick={() => run(copilotToggle)}
          disabled={busy || !bridgeReachable || !(copilot?.enabled ?? false)}
        >
          {copilot?.active ? "Disattiva" : "Attiva"}
        </Button>
      </div>
    </div>
  );
};
