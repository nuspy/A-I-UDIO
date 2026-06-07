import { useState } from "react";
import { useTranslation } from "react-i18next";
import { X } from "lucide-react";
import type { AppSettings } from "@/lib/settings";

const VOICES = [
  ["im_nicola", "Italiano (M)"], ["if_sara", "Italiano (F)"],
  ["af_heart", "English US (F)"], ["am_michael", "English US (M)"],
  ["ff_siwis", "Français (F)"], ["ef_dora", "Español (F)"],
];

export function SettingsSheet({
  initial, onClose, onSave,
}: {
  initial: AppSettings;
  onClose: () => void;
  onSave: (s: AppSettings) => void;
}) {
  const { t, i18n } = useTranslation();
  const [s, setS] = useState<AppSettings>(initial);

  const field = "w-full rounded-lg bg-panel border border-slate-700 px-3 py-2 text-sm";

  return (
    <div className="fixed inset-0 bg-black/60 z-50 flex items-end" onClick={onClose}>
      <div className="w-full bg-bg rounded-t-2xl p-4 safe-bottom" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between mb-3">
          <h2 className="text-lg font-semibold">{t("settings")}</h2>
          <button onClick={onClose}><X /></button>
        </div>
        <div className="space-y-3">
          <label className="block text-sm">{t("gatewayUrl")}
            <input className={field} value={s.gatewayUrl}
              onChange={(e) => setS({ ...s, gatewayUrl: e.target.value })}
              placeholder="ws://100.x.y.z:8771" />
          </label>
          <label className="block text-sm">{t("token")}
            <input className={field} value={s.token} type="password"
              onChange={(e) => setS({ ...s, token: e.target.value })} />
          </label>
          <label className="block text-sm">{t("language")}
            <select className={field} value={s.lang}
              onChange={(e) => { setS({ ...s, lang: e.target.value }); i18n.changeLanguage(e.target.value); }}>
              <option value="it">Italiano</option>
              <option value="en">English</option>
            </select>
          </label>
          <label className="block text-sm">{t("voice")}
            <select className={field} value={s.voice}
              onChange={(e) => setS({ ...s, voice: e.target.value })}>
              {VOICES.map(([v, lbl]) => <option key={v} value={v}>{lbl}</option>)}
            </select>
          </label>
          <button className="w-full rounded-lg bg-accent text-white py-2.5 font-medium mt-2"
            onClick={() => onSave(s)}>{t("save")}</button>
        </div>
      </div>
    </div>
  );
}
