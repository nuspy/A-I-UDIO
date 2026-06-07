import { Preferences } from "@capacitor/preferences";

export interface AppSettings {
  /** URL del voice gateway, es. ws://100.x.y.z:8771 (IP Tailscale del PC). */
  gatewayUrl: string;
  /** Token condiviso (gateway_auth_token lato backend). */
  token: string;
  /** Lingua di default per STT/TTS. */
  lang: string;
  /** Voce TTS (es. im_nicola, if_sara, af_heart...). */
  voice: string;
}

const KEY = "callapicall.settings";

export const DEFAULT_SETTINGS: AppSettings = {
  gatewayUrl: "ws://100.64.0.1:8771",
  token: "change-me-control-token",
  lang: "it",
  voice: "im_nicola",
};

export async function loadSettings(): Promise<AppSettings> {
  const { value } = await Preferences.get({ key: KEY });
  if (!value) return { ...DEFAULT_SETTINGS };
  try {
    return { ...DEFAULT_SETTINGS, ...JSON.parse(value) };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

export async function saveSettings(s: AppSettings): Promise<void> {
  await Preferences.set({ key: KEY, value: JSON.stringify(s) });
}
