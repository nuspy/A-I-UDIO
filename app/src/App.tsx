import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Settings as SettingsIcon, Trash2, Wifi, WifiOff, ImagePlus } from "lucide-react";
import { toast } from "sonner";
import { ChatView } from "@/components/ChatView";
import { TalkButton } from "@/components/TalkButton";
import { OutputSelector } from "@/components/OutputSelector";
import { SettingsSheet } from "@/components/SettingsSheet";
import { VoiceController } from "@/lib/controller";
import { loadSettings, saveSettings, type AppSettings, DEFAULT_SETTINGS } from "@/lib/settings";
import type { AudioOutputMode } from "@/lib/audioOutput";
import { useChat } from "@/store/chat";

export default function App() {
  const { t, i18n } = useTranslation();
  const [settings, setSettings] = useState<AppSettings>(DEFAULT_SETTINGS);
  const [showSettings, setShowSettings] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const controllerRef = useRef<VoiceController | null>(null);
  const connected = useChat((s) => s.connected);
  const clear = useChat((s) => s.clear);

  useEffect(() => {
    loadSettings().then((s) => {
      setSettings(s);
      i18n.changeLanguage(s.lang);
      controllerRef.current = new VoiceController(s);
      controllerRef.current.applyOutput();
      setLoaded(true);
    });
  }, []);

  const onSave = async (s: AppSettings) => {
    await saveSettings(s);
    setSettings(s);
    controllerRef.current?.updateSettings(s);
    setShowSettings(false);
    toast.success("OK");
  };

  const onChangeOutput = async (mode: AudioOutputMode) => {
    await controllerRef.current?.cancel(); // ferma eventuale sessione in corso
    const s = { ...settings, output: mode };
    setSettings(s);
    await saveSettings(s);
    controllerRef.current?.updateSettings(s);
    await controllerRef.current?.applyOutput();
  };

  if (!loaded || !controllerRef.current) return null;

  return (
    <div className="h-full flex flex-col bg-bg">
      <header className="safe-top flex items-center justify-between px-4 py-3 border-b border-slate-800">
        <h1 className="text-base font-semibold">{t("title")}</h1>
        <div className="flex items-center gap-3">
          <span className={connected ? "text-emerald-400" : "text-slate-500"} title={connected ? t("connected") : t("disconnected")}>
            {connected ? <Wifi size={18} /> : <WifiOff size={18} />}
          </span>
          <button onClick={() => controllerRef.current?.attachImage()} aria-label={t("attachImage")}><ImagePlus size={18} className="text-slate-400" /></button>
          <button onClick={clear} aria-label={t("clearChat")}><Trash2 size={18} className="text-slate-400" /></button>
          <button onClick={() => setShowSettings(true)} aria-label={t("settings")}><SettingsIcon size={18} className="text-slate-400" /></button>
        </div>
      </header>

      <ChatView />

      <footer className="safe-bottom px-4 pt-3 pb-5 border-t border-slate-800 flex flex-col gap-3">
        <OutputSelector value={settings.output} onChange={onChangeOutput} />
        <TalkButton controller={controllerRef.current} output={settings.output} />
      </footer>

      {showSettings && (
        <SettingsSheet initial={settings} onClose={() => setShowSettings(false)} onSave={onSave} />
      )}
    </div>
  );
}
