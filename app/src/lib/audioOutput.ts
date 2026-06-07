import { registerPlugin } from "@capacitor/core";

export type AudioOutputMode = "speaker" | "earpiece" | "bluetooth";

interface AudioOutputPlugin {
  setOutput(options: { mode: AudioOutputMode }): Promise<{ ok: boolean; mode: string }>;
  clear(): Promise<void>;
}

const AudioOutput = registerPlugin<AudioOutputPlugin>("AudioOutput");

/** Instrada l'uscita audio sul dispositivo scelto (no-op su web). */
export async function setAudioOutput(mode: AudioOutputMode): Promise<void> {
  try {
    await AudioOutput.setOutput({ mode });
  } catch {
    /* web/dev o plugin assente: ignora */
  }
}

export async function clearAudioOutput(): Promise<void> {
  try {
    await AudioOutput.clear();
  } catch {
    /* ignora */
  }
}

/** earpiece e bluetooth = full-duplex (parla e ascolta insieme); speaker = a turni. */
export function isDuplex(mode: AudioOutputMode): boolean {
  return mode === "earpiece" || mode === "bluetooth";
}
