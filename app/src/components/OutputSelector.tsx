import { Ear, Volume2, Bluetooth } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { AudioOutputMode } from "@/lib/audioOutput";

const OPTIONS: { mode: AudioOutputMode; icon: typeof Ear; key: string }[] = [
  { mode: "earpiece", icon: Ear, key: "outEarpiece" },
  { mode: "speaker", icon: Volume2, key: "outSpeaker" },
  { mode: "bluetooth", icon: Bluetooth, key: "outBluetooth" },
];

export function OutputSelector({
  value,
  onChange,
}: {
  value: AudioOutputMode;
  onChange: (m: AudioOutputMode) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex gap-2 justify-center">
      {OPTIONS.map(({ mode, icon: Icon, key }) => (
        <button
          key={mode}
          onClick={() => onChange(mode)}
          className={`flex flex-col items-center gap-1 px-4 py-2 rounded-xl text-xs transition-colors ${
            value === mode ? "bg-accent text-white" : "bg-panel text-slate-400"
          }`}
        >
          <Icon size={20} />
          {t(key)}
        </button>
      ))}
    </div>
  );
}
