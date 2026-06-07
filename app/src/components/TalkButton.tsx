import { useRef, useState } from "react";
import { Mic, Brain, Volume2, Lock, Phone, PhoneOff } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useChat } from "@/store/chat";
import type { VoiceController } from "@/lib/controller";
import { isDuplex, type AudioOutputMode } from "@/lib/audioOutput";

const DRAG_THRESHOLD = 60; // px verso l'alto per bloccare la modalità continua

export function TalkButton({
  controller,
  output,
}: {
  controller: VoiceController;
  output: AudioOutputMode;
}) {
  const { t } = useTranslation();
  const phase = useChat((s) => s.phase);
  const duplex = isDuplex(output);

  // --- comune: colore/icona/etichetta dallo stato ---
  const color =
    phase === "speaking" ? "bg-accent2"
    : phase === "reasoning" ? "bg-amber-600"
    : phase === "listening" ? "bg-accent"
    : "bg-slate-700";
  const label =
    phase === "speaking" ? t("speaking")
    : phase === "reasoning" ? t("reasoning")
    : phase === "listening" ? t("listening")
    : t("idle");

  // ====== AURICOLARE / BLUETOOTH: toggle comunicazione ======
  const [active, setActive] = useState(false);
  if (duplex) {
    const toggle = async () => setActive(await controller.toggleDuplex());
    const Icon = active ? PhoneOff : Phone;
    return (
      <div className="flex flex-col items-center gap-2 select-none">
        <div className="text-sm text-slate-400 h-5">{active ? label : t("tapToCall")}</div>
        <button
          className={`w-28 h-28 rounded-full ${active ? color : "bg-emerald-600"} text-white shadow-lg flex items-center justify-center transition-all ${active && phase !== "listening" ? "animate-pulse" : ""}`}
          onClick={toggle}
        >
          <Icon size={44} />
        </button>
        <div className="text-xs text-slate-500 mt-1">
          {active ? t("tapToHangup") : t("duplexHint")}
        </div>
      </div>
    );
  }

  // ====== VIVA VOCE: hold + drag-up (a turni) ======
  const startY = useRef<number | null>(null);
  const [locked, setLocked] = useState(false);
  const [pressing, setPressing] = useState(false);

  const begin = async (y: number) => {
    startY.current = y;
    setLocked(false);
    setPressing(true);
    await controller.onPressStart();
  };
  const move = (y: number) => {
    if (startY.current == null || locked) return;
    if (startY.current - y > DRAG_THRESHOLD) {
      setLocked(true);
      controller.lockContinuous();
    }
  };
  const end = async () => {
    if (!pressing) return;
    setPressing(false);
    startY.current = null;
    await controller.onPressEnd();
    setLocked(false);
  };

  const Icon = phase === "speaking" ? Volume2 : phase === "reasoning" ? Brain : Mic;
  return (
    <div className="flex flex-col items-center gap-2 select-none">
      <div className="text-sm text-slate-400 h-5">
        {locked ? <span className="flex items-center gap-1 text-accent2"><Lock size={14}/> {t("continuousHint")}</span> : label}
      </div>
      <button
        className={`w-28 h-28 rounded-full ${color} text-white shadow-lg flex items-center justify-center transition-all touch-none ${pressing ? "scale-110" : ""} ${phase !== "idle" && phase !== "listening" ? "animate-pulse" : ""}`}
        onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); begin(e.clientY); }}
        onPointerMove={(e) => move(e.clientY)}
        onPointerUp={() => end()}
        onPointerCancel={() => end()}
      >
        <Icon size={44} />
      </button>
      <div className="text-xs text-slate-500 mt-1">{t("holdToTalk")} · {t("continuousHint")}</div>
    </div>
  );
}
