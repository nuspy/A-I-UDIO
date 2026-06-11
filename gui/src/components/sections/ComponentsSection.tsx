import React, { useState } from "react";
import { Play, RefreshCw, Square } from "lucide-react";
import { Button } from "../ui/Button";
import { useStatusStore } from "@/stores/statusStore";
import {
  clearStopSentinel,
  componentAction,
  isPortOpen,
  startSupervisor,
} from "@/lib/api/bridgeApi";

const STATE_STYLE: Record<string, string> = {
  running: "bg-green-500/20 text-green-400",
  loading: "bg-amber-500/20 text-amber-400",
  stopping: "bg-amber-500/20 text-amber-400",
  blocked: "bg-orange-500/20 text-orange-400",
  error: "bg-red-500/20 text-red-400",
  stopped: "bg-mid-gray/20 text-text/60",
  disabled: "bg-mid-gray/10 text-text/40",
  unreachable: "bg-red-500/20 text-red-400",
};

const STATE_LABEL: Record<string, string> = {
  running: "in esecuzione",
  loading: "in caricamento",
  stopping: "in arresto",
  blocked: "bloccato",
  error: "errore",
  stopped: "fermo",
  disabled: "disabilitato",
  unreachable: "irraggiungibile",
};

interface CardProps {
  title: string;
  description: string;
  state: string;
  detail?: string | null;
  children?: React.ReactNode;
  actions?: React.ReactNode;
}

const ComponentCard: React.FC<CardProps> = ({
  title,
  description,
  state,
  detail,
  children,
  actions,
}) => (
  <div className="rounded-lg border border-mid-gray/20 p-4 space-y-2">
    <div className="flex items-center gap-2">
      <span className="font-medium text-sm">{title}</span>
      <span
        className={`text-xs px-2 py-0.5 rounded-full ${STATE_STYLE[state] ?? STATE_STYLE.stopped}`}
      >
        {STATE_LABEL[state] ?? state}
      </span>
      <div className="ms-auto flex gap-1.5">{actions}</div>
    </div>
    <p className="text-xs text-text/60">{description}</p>
    {detail && <p className="text-xs text-amber-400">{detail}</p>}
    {children}
  </div>
);

export const ComponentsSection: React.FC = () => {
  const components = useStatusStore((s) => s.components);
  const bridgeReachable = useStatusStore((s) => s.bridgeReachable);
  const refreshComponents = useStatusStore((s) => s.refreshComponents);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const act = async (
    component: "main" | "handy" | "hermes" | "gateway",
    action: "start" | "stop" | "restart",
  ) => {
    setBusy(`${component}:${action}`);
    setMessage(null);
    try {
      await componentAction(component, action);
      setMessage(`${component}: ${action} inviato.`);
    } catch (e) {
      setMessage(`${component}: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(null);
      setTimeout(refreshComponents, 1500);
    }
  };

  // Avvio del main quando il control server e' GIU': sentinella via Tauri,
  // attesa che il supervisore (se attivo) rilanci, altrimenti lo si avvia.
  const startMainOffline = async () => {
    setBusy("main:start");
    setMessage("Rimuovo la sentinella e attendo il supervisore...");
    try {
      await clearStopSentinel();
      for (let i = 0; i < 8; i++) {
        await new Promise((r) => setTimeout(r, 1000));
        if (await isPortOpen(8770)) {
          setMessage("Main ripartito (supervisore attivo).");
          return;
        }
      }
      setMessage("Supervisore non attivo: lo avvio...");
      await startSupervisor();
      for (let i = 0; i < 20; i++) {
        await new Promise((r) => setTimeout(r, 1000));
        if (await isPortOpen(8770)) {
          setMessage("Main avviato.");
          return;
        }
      }
      setMessage("Il main non è partito entro 20s: vedi ptt-supervisor.log.");
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
      refreshComponents();
    }
  };

  const ActionButton: React.FC<{
    label: string;
    icon: React.ReactNode;
    onClick: () => void;
    variant?: "secondary" | "danger-ghost";
    disabled?: boolean;
  }> = ({ label, icon, onClick, variant = "secondary", disabled }) => (
    <Button
      variant={variant}
      size="sm"
      onClick={onClick}
      disabled={disabled || busy !== null}
      title={label}
    >
      <span className="flex items-center gap-1">
        {icon}
        {label}
      </span>
    </Button>
  );

  const main = components?.main;
  const session = main?.session;

  return (
    <div className="max-w-3xl w-full mx-auto space-y-4">
      <div>
        <h1 className="text-xl font-semibold mb-2">Componenti</h1>
        <p className="text-sm text-text/60">
          Stato e controllo dei processi del sistema. Il main si riavvia
          tramite il supervisore run-ptt; lo stop lo tiene fermo finché non
          premi Avvia.
        </p>
      </div>

      {message && (
        <div className="rounded-lg border border-mid-gray/30 bg-mid-gray/10 p-3 text-sm">
          {message}
        </div>
      )}

      <ComponentCard
        title="Main (call-bridge)"
        description="Istanza unica: control server (:8770), hotkey PTT, overlay, keep-alive modelli."
        state={bridgeReachable ? (main?.stopping ? "stopping" : "running") : "unreachable"}
        detail={
          bridgeReachable && main?.pid ? `PID ${main.pid}` : undefined
        }
        actions={
          bridgeReachable ? (
            <>
              <ActionButton
                label="Riavvia"
                icon={<RefreshCw width={13} height={13} />}
                onClick={() => act("main", "restart")}
              />
              <ActionButton
                label="Ferma"
                variant="danger-ghost"
                icon={<Square width={13} height={13} />}
                onClick={() => act("main", "stop")}
              />
            </>
          ) : (
            <ActionButton
              label="Avvia"
              icon={<Play width={13} height={13} />}
              onClick={startMainOffline}
            />
          )
        }
      >
        {session?.active && (
          <p className="text-xs text-text/60">
            Sessione voce attiva ({session.mode}, fase {session.phase}).
          </p>
        )}
      </ComponentCard>

      <ComponentCard
        title="Voice gateway"
        description="WebSocket per l'app Android (:8771) + media server (:8772)."
        state={bridgeReachable ? (components?.gateway?.state ?? "stopped") : "unreachable"}
        actions={
          <ActionButton
            label="Riavvia main"
            icon={<RefreshCw width={13} height={13} />}
            onClick={() => act("main", "restart")}
            disabled={!bridgeReachable}
          />
        }
      />

      <ComponentCard
        title="Handy (STT/TTS)"
        description="Motore speech-to-text e text-to-speech (:8720)."
        state={bridgeReachable ? (components?.handy?.state ?? "stopped") : "unreachable"}
        detail={components?.handy?.detail}
        actions={
          <>
            <ActionButton
              label="Avvia"
              icon={<Play width={13} height={13} />}
              onClick={() => act("handy", "start")}
              disabled={!bridgeReachable}
            />
            <ActionButton
              label="Riavvia"
              icon={<RefreshCw width={13} height={13} />}
              onClick={() => act("handy", "restart")}
              disabled={!bridgeReachable}
            />
            <ActionButton
              label="Ferma"
              variant="danger-ghost"
              icon={<Square width={13} height={13} />}
              onClick={() => act("handy", "stop")}
              disabled={!bridgeReachable}
            />
          </>
        }
      >
        {components?.handy?.models && (
          <div className="text-xs text-text/60 space-y-0.5">
            <p>
              STT:{" "}
              {components.handy.models?.stt?.loaded
                ? `caricato (${components.handy.models?.stt?.current_model ?? "?"})`
                : "non caricato"}
            </p>
            <p>
              TTS:{" "}
              {components.handy.models?.tts?.loaded
                ? `caricato (${components.handy.models?.tts?.current_model ?? "?"})`
                : "non caricato"}
              {typeof components.handy.models?.idle_seconds === "number" &&
                ` — inattivo da ${components.handy.models.idle_seconds}s`}
            </p>
          </div>
        )}
      </ComponentCard>

      <ComponentCard
        title="Hermes (agente)"
        description="Cervello della conversazione: agente ACP in WSL oppure server HTTP (:8780)."
        state={bridgeReachable ? (components?.hermes?.state ?? "stopped") : "unreachable"}
        detail={components?.hermes?.detail}
        actions={
          <>
            <ActionButton
              label="Avvia"
              icon={<Play width={13} height={13} />}
              onClick={() => act("hermes", "start")}
              disabled={!bridgeReachable}
            />
            <ActionButton
              label="Riavvia"
              icon={<RefreshCw width={13} height={13} />}
              onClick={() => act("hermes", "restart")}
              disabled={!bridgeReachable}
            />
          </>
        }
      />

      <ComponentCard
        title="Avatar worker (MuseTalk)"
        description="Worker video per il lipsync dell'identità sulla webcam virtuale."
        state={
          bridgeReachable ? (components?.avatar_worker?.state ?? "stopped") : "unreachable"
        }
        detail={
          components?.avatar_worker?.persona
            ? `identità attiva: ${components.avatar_worker.persona}`
            : undefined
        }
      />
    </div>
  );
};
