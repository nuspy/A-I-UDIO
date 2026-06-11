// Client del control server di call-bridge (Flask, default 127.0.0.1:8770).
// Il token Bearer viene letto da call-bridge/config.json tramite il comando
// Tauri `read_bridge_config` (vedi initBridgeApi in App.tsx): niente da
// incollare a mano. I tipi rispecchiano i payload dei blueprint api_*.py.

import { invoke } from "@tauri-apps/api/core";

let baseUrl = "http://127.0.0.1:8770";
let authToken = "";

export interface BridgeConfigFile {
  control_host?: string;
  control_port?: number;
  control_auth_token?: string;
  [key: string]: unknown;
}

/** Legge host/porta/token dal config.json del backend (via Tauri). */
export async function initBridgeApi(): Promise<void> {
  try {
    const raw = await invoke<string>("read_bridge_config");
    const cfg = JSON.parse(raw) as BridgeConfigFile;
    const host = cfg.control_host || "127.0.0.1";
    const port = cfg.control_port || 8770;
    baseUrl = `http://${host === "0.0.0.0" ? "127.0.0.1" : host}:${port}`;
    authToken = cfg.control_auth_token || "";
  } catch (e) {
    console.error("initBridgeApi: config.json non leggibile", e);
  }
}

export class BridgeError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function req<T>(
  method: string,
  path: string,
  body?: unknown,
  timeoutMs = 15000,
): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${baseUrl}${path}`, {
      method,
      signal: ctrl.signal,
      headers: {
        ...(authToken ? { Authorization: `Bearer ${authToken}` } : {}),
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new BridgeError(
        res.status,
        (data as any)?.error ?? (data as any)?.message ?? `HTTP ${res.status}`,
      );
    }
    return data as T;
  } finally {
    clearTimeout(timer);
  }
}

// --- stato e chiamate -------------------------------------------------------

export interface BridgeStatus {
  session_active?: boolean;
  phone?: { state?: string; number?: string | null; since?: string | null };
  handy?: Record<string, unknown>;
  [key: string]: unknown;
}

export const getHealth = () => req<{ status: string }>("GET", "/health", undefined, 3000);
export const getStatus = () => req<BridgeStatus>("GET", "/status", undefined, 5000);
export const prepare = (tts = true, stt_model?: string | null) =>
  req("POST", "/prepare", { tts, stt_model }, 240000);
export const placeCall = (body: {
  number: string;
  voice?: string;
  lang?: string;
  transport?: string;
  greeting?: string;
}) => req<Record<string, unknown>>("POST", "/call", body, 120000);
export const hangup = () => req("POST", "/hangup", {}, 30000);
export const getTransport = (refresh = false) =>
  req<{ selected: string | null; mode: string }>(
    "GET",
    `/transport${refresh ? "?refresh=1" : ""}`,
    undefined,
    30000,
  );
export const getModelsAvailable = () =>
  req<Record<string, any>>("GET", "/models/available", undefined, 15000);

// --- sessioni voce (≡ hotkey) ----------------------------------------------

export interface SessionState {
  active: boolean;
  mode: "half" | "full" | "limited" | null;
  phase: "idle" | "listening" | "reasoning" | "speaking";
}

export const sessionStart = (mode: "half" | "full" | "limited") =>
  req<{ status: string; mode: string }>("POST", "/session/start", { mode }, 240000);
export const sessionStop = () => req<{ status: string }>("POST", "/session/stop", {});
export const getSessionState = () =>
  req<SessionState>("GET", "/session/state", undefined, 4000);
export const copilotToggle = () =>
  req<{ active: boolean }>("POST", "/copilot/toggle", {}, 30000);
export const getCopilotState = () =>
  req<{ enabled: boolean; active: boolean }>("GET", "/copilot/state", undefined, 4000);

// --- configurazione ----------------------------------------------------------

export interface BridgeConfig {
  config: Record<string, unknown>;
  restart_required_fields: string[];
}

export const getConfig = () => req<BridgeConfig>("GET", "/config");
export const putConfig = (updates: Record<string, unknown>) =>
  req<{ applied: string[]; requires_restart: string[]; rejected: Record<string, string> }>(
    "PUT",
    "/config",
    { updates },
  );

// --- componenti ---------------------------------------------------------------

export interface ComponentsStatus {
  main: { state: string; pid?: number; stopping?: boolean; session?: SessionState | null };
  gateway: { state: string; port?: number };
  handy: { state: string; detail?: string; models?: Record<string, any> | null };
  hermes: { state: string; mode?: string; detail?: string | null };
  avatar_worker: { state: string; persona?: string | null };
}

export const getComponentsStatus = () =>
  req<ComponentsStatus>("GET", "/components/status", undefined, 12000);
export const componentAction = (
  component: "main" | "handy" | "hermes" | "gateway",
  action: "start" | "stop" | "restart",
) => req("POST", `/components/${component}/${action}`, {}, 90000);

// --- persone / avatar ----------------------------------------------------------

export interface Persona {
  name: string;
  voice: { engine?: string; voice?: string };
  clips: string[];
  clip_count: number;
}

export const getPersonas = () =>
  req<{ personas: Persona[] }>("GET", "/personas");
export const createPersona = (name: string, voice: { engine?: string; voice?: string }) =>
  req("POST", "/personas", { name, voice });
export const updatePersona = (name: string, voice: { engine?: string; voice?: string }) =>
  req("PUT", `/personas/${encodeURIComponent(name)}`, { voice });
export const deletePersona = (name: string) =>
  req("DELETE", `/personas/${encodeURIComponent(name)}`);
export const deletePersonaClip = (name: string, clip: string) =>
  req("DELETE", `/personas/${encodeURIComponent(name)}/clips/${encodeURIComponent(clip)}`);

export async function uploadPersonaClip(name: string, file: File): Promise<string[]> {
  const form = new FormData();
  form.append("clip", file, file.name);
  const res = await fetch(
    `${baseUrl}/personas/${encodeURIComponent(name)}/clips`,
    {
      method: "POST",
      headers: authToken ? { Authorization: `Bearer ${authToken}` } : {},
      body: form,
    },
  );
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new BridgeError(res.status, (data as any)?.error ?? `HTTP ${res.status}`);
  return (data as any).clips ?? [];
}

export const avatarStart = (persona: string) =>
  req<{ status: string; persona: string }>("POST", "/avatar/start", { persona }, 600000);
export const avatarStop = () => req("POST", "/avatar/stop", {});
export const getAvatarState = () =>
  req<{ running: boolean; persona: string | null }>("GET", "/avatar/state", undefined, 4000);
export const avatarSpeak = (text: string, voice?: string, lang?: string) =>
  req<{ status: string; duration_ms?: number; voice?: string }>(
    "POST",
    "/avatar/speak",
    { text, voice, lang },
    300000,
  );

// --- diagnostica (test guidati) -------------------------------------------------

export const diagMic = (device?: number, seconds = 1) =>
  req<{ ok: boolean; rms?: number; peak?: number; device_name?: string; error?: string }>(
    "GET",
    `/diag/mic?seconds=${seconds}${device !== undefined ? `&device=${device}` : ""}`,
    undefined,
    20000,
  );
export const diagEcho = (seconds = 3) =>
  req<{ ok: boolean; rms?: number; error?: string }>(
    "POST",
    "/diag/echo",
    { seconds },
    40000,
  );
export const diagLoopback = () =>
  req<{ ok: boolean; device_name?: string; rms?: number; error?: string }>(
    "GET",
    "/diag/loopback",
    undefined,
    20000,
  );
export const diagHandy = () =>
  req<{ ok: boolean; health?: boolean; models?: any; error?: string }>(
    "GET",
    "/diag/handy",
    undefined,
    15000,
  );
export const diagHermes = () =>
  req<{ ok: boolean; state?: string; mode?: string; detail?: string }>(
    "GET",
    "/diag/hermes",
    undefined,
    15000,
  );
export const diagAcp = () =>
  req<{ ok: boolean; wsl_ok?: boolean; agent_ready?: boolean; note?: string }>(
    "GET",
    "/diag/acp",
    undefined,
    30000,
  );
export const diagTtsRoundtrip = (text?: string) =>
  req<{ ok: boolean; spoken?: string; heard?: string; match?: number; error?: string }>(
    "POST",
    "/diag/tts-roundtrip",
    { text },
    300000,
  );

// --- fallback locali (control server giu') ---------------------------------------

export const isPortOpen = (port: number) => invoke<boolean>("is_port_open", { port });
export const startSupervisor = () => invoke<string>("start_supervisor");
export const clearStopSentinel = () => invoke<boolean>("clear_stop_sentinel");
