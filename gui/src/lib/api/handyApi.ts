// Client dell'API REST di Handy (axum, default 127.0.0.1:8720).
// Stesse route usate dalla GUI di Handy (src/lib/api/callApi.ts di Handy-API):
// qui il Control Center le pilota direttamente per il bridge dei settings
// (modelli TTS/STT) e per la gestione delle voci clonate.

const API_BASE = "http://127.0.0.1:8720";

export class HandyError extends Error {}

async function jsonOrThrow(res: Response): Promise<any> {
  const body = await res.json().catch(() => ({}));
  if (!res.ok && body?.message === undefined) {
    throw new HandyError(`HTTP ${res.status}`);
  }
  return body;
}

export const handyHealth = async (): Promise<boolean> => {
  try {
    const res = await fetch(`${API_BASE}/health`, { signal: AbortSignal.timeout(3000) });
    return res.ok;
  } catch {
    return false;
  }
};

// --- modelli -----------------------------------------------------------------

export interface HandyVoice {
  voice: string;
  lang: string;
  language: string;
}

export interface ModelsAvailable {
  tts: { engine: string; voices: HandyVoice[]; selected_model: string };
  stt: { loaded: boolean; current_model: string | null };
}

export const modelsAvailable = async (): Promise<ModelsAvailable> =>
  jsonOrThrow(await fetch(`${API_BASE}/models/available`));

export const modelsStatus = async (): Promise<any> =>
  jsonOrThrow(await fetch(`${API_BASE}/models/status`));

export const modelsLoad = async (opts: { stt_model?: string | null; tts?: boolean }) =>
  jsonOrThrow(
    await fetch(`${API_BASE}/models/load`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts),
    }),
  );

export const modelsUnload = async (component: "stt" | "tts" | "all") =>
  jsonOrThrow(
    await fetch(`${API_BASE}/models/unload`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ component }),
    }),
  );

// --- voci clonate (stessa superficie della sezione Voci di Handy) -------------

export interface ClonedVoice {
  name: string;
  format: string;
  size_bytes: number;
  modified: string;
}

export async function listClonedVoices(): Promise<ClonedVoice[]> {
  const body = await jsonOrThrow(await fetch(`${API_BASE}/voices/cloned`));
  return body.voices ?? [];
}

async function blobToBase64(blob: Blob): Promise<string> {
  const buf = new Uint8Array(await blob.arrayBuffer());
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < buf.length; i += chunk) {
    binary += String.fromCharCode(...buf.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export async function cloneVoice(
  name: string,
  audio: Blob,
  format: "wav" | "mp3" | "flac" | "ogg",
): Promise<string[]> {
  const audio_b64 = await blobToBase64(audio);
  const body = await jsonOrThrow(
    await fetch(`${API_BASE}/voices/clone`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, audio_b64, format }),
    }),
  );
  if (body.status !== "ok") throw new HandyError(body.message ?? "clonazione fallita");
  return body.voices ?? [];
}

export async function deleteClonedVoice(name: string): Promise<string[]> {
  const body = await jsonOrThrow(
    await fetch(`${API_BASE}/voices/cloned/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  );
  if (body.status !== "ok") throw new HandyError(body.message ?? "cancellazione fallita");
  return body.voices ?? [];
}

// --- sintesi di prova ----------------------------------------------------------

export interface TtsTestResult {
  status: string;
  audio_b64: string;
  sample_rate: number;
  duration_ms: number;
  voice: string;
  message?: string;
}

export async function ttsTest(
  text: string,
  opts: { voice?: string; lang?: string; speed?: number } = {},
): Promise<TtsTestResult> {
  const body = (await jsonOrThrow(
    await fetch(`${API_BASE}/tts/test`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, ...opts }),
    }),
  )) as TtsTestResult;
  if (body.status !== "ok") throw new HandyError(body.message ?? "sintesi fallita");
  return body;
}

export function wavUrlFromBase64(b64: string): string {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return URL.createObjectURL(new Blob([bytes], { type: "audio/wav" }));
}
