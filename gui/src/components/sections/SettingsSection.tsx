import React, { useEffect, useMemo } from "react";
import { RefreshCw, Save, Undo2 } from "lucide-react";
import { Button } from "../ui/Button";
import { useConfigStore } from "@/stores/configStore";
import { useStatusStore } from "@/stores/statusStore";
import { componentAction } from "@/lib/api/bridgeApi";

/** Gruppi del form: il primo prefisso che combacia assegna il campo. */
const GROUPS: { title: string; prefixes: string[] }[] = [
  { title: "Sessione e voce", prefixes: ["default_", "tts_speed", "barge_in_"] },
  { title: "Push-to-talk", prefixes: ["push_to_talk_", "ptt_"] },
  { title: "Copilota", prefixes: ["copilot_"] },
  { title: "Avatar / Identità", prefixes: ["avatar_"] },
  { title: "Gateway app Android", prefixes: ["gateway_"] },
  { title: "Telefono Android", prefixes: ["phone_", "auth_token", "poll_status_"] },
  { title: "Modem GSM", prefixes: ["gsm_", "call_transport"] },
  { title: "Hermes / agente ACP", prefixes: ["hermes_", "acp_"] },
  { title: "Handy", prefixes: ["handy_"] },
  { title: "Audio HFP (telefonate)", prefixes: ["hfp_", "sample_rate", "block_ms"] },
  { title: "Control server", prefixes: ["control_"] },
];

/** Campi lunghi resi come textarea. */
const LONG_FIELDS = new Set(["copilot_preamble", "acp_wsl_command", "acp_voice_preamble"]);

export const SettingsSection: React.FC = () => {
  const {
    config,
    restartRequiredFields,
    pending,
    saving,
    lastSave,
    error,
    load,
    setPending,
    save,
    discardPending,
  } = useConfigStore();
  const bridgeReachable = useStatusStore((s) => s.bridgeReachable);

  useEffect(() => {
    if (bridgeReachable && !config) load();
  }, [bridgeReachable, config, load]);

  const grouped = useMemo(() => {
    if (!config) return [];
    const assigned = new Set<string>();
    const out = GROUPS.map((g) => ({ title: g.title, keys: [] as string[] }));
    const misc: string[] = [];
    for (const key of Object.keys(config)) {
      const gi = GROUPS.findIndex((g) =>
        g.prefixes.some((p) => key === p || key.startsWith(p)),
      );
      if (gi >= 0) {
        out[gi].keys.push(key);
        assigned.add(key);
      } else {
        misc.push(key);
      }
    }
    if (misc.length) out.push({ title: "Varie", keys: misc });
    return out.filter((g) => g.keys.length > 0);
  }, [config]);

  if (!config) {
    return (
      <div className="max-w-3xl w-full mx-auto">
        <h1 className="text-xl font-semibold mb-2">Impostazioni</h1>
        <p className="text-sm text-text/60">
          {bridgeReachable
            ? "Caricamento configurazione..."
            : "Control server non raggiungibile."}
        </p>
        {error && <p className="text-sm text-red-400 mt-2">{error}</p>}
      </div>
    );
  }

  const currentValue = (key: string) =>
    key in pending ? pending[key] : config[key];

  const renderField = (key: string) => {
    const value = currentValue(key);
    const original = config[key];
    const dirty = key in pending;
    const needsRestart = restartRequiredFields.includes(key);

    let control: React.ReactNode;
    if (typeof original === "boolean") {
      control = (
        <label className="inline-flex items-center cursor-pointer">
          <input
            type="checkbox"
            className="sr-only peer"
            checked={Boolean(value)}
            onChange={(e) => setPending(key, e.target.checked)}
          />
          <div className="relative w-11 h-6 bg-mid-gray/20 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:start-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-background-ui" />
        </label>
      );
    } else if (LONG_FIELDS.has(key)) {
      control = (
        <textarea
          value={String(value ?? "")}
          rows={3}
          onChange={(e) => setPending(key, e.target.value)}
          className="w-full px-2 py-1.5 text-xs font-mono bg-background border border-mid-gray/40 rounded-lg focus:outline-none focus:ring-1 focus:ring-logo-primary"
        />
      );
    } else if (typeof original === "number") {
      control = (
        <input
          type="number"
          step="any"
          value={value === null || value === undefined ? "" : Number(value)}
          onChange={(e) =>
            setPending(
              key,
              e.target.value === "" ? null : Number(e.target.value),
            )
          }
          className="w-36 px-2 py-1 text-sm bg-background border border-mid-gray/40 rounded-lg focus:outline-none focus:ring-1 focus:ring-logo-primary"
        />
      );
    } else if (original === null) {
      // Campi opzionali (device audio, modello STT): vuoto = null.
      control = (
        <input
          type="text"
          value={value === null || value === undefined ? "" : String(value)}
          placeholder="(default)"
          onChange={(e) => {
            const v = e.target.value.trim();
            setPending(key, v === "" ? null : /^-?\d+$/.test(v) ? Number(v) : v);
          }}
          className="w-36 px-2 py-1 text-sm bg-background border border-mid-gray/40 rounded-lg focus:outline-none focus:ring-1 focus:ring-logo-primary"
        />
      );
    } else {
      control = (
        <input
          type="text"
          value={String(value ?? "")}
          onChange={(e) => setPending(key, e.target.value)}
          className="w-64 px-2 py-1 text-sm bg-background border border-mid-gray/40 rounded-lg focus:outline-none focus:ring-1 focus:ring-logo-primary"
        />
      );
    }

    return (
      <div
        key={key}
        className={`flex items-start justify-between gap-4 px-4 py-2 ${
          dirty ? "bg-logo-primary/5" : ""
        }`}
      >
        <div className="min-w-0 pt-1">
          <p className="text-sm font-mono truncate" title={key}>
            {key}
            {dirty && <span className="text-logo-primary"> *</span>}
          </p>
          {needsRestart && (
            <p className="text-[11px] text-amber-400">richiede riavvio del main</p>
          )}
        </div>
        <div className="shrink-0">{control}</div>
      </div>
    );
  };

  return (
    <div className="max-w-3xl w-full mx-auto space-y-5 pb-16">
      <div className="flex items-start gap-3">
        <div className="flex-1">
          <h1 className="text-xl font-semibold mb-2">Impostazioni</h1>
          <p className="text-sm text-text/60">
            Parametri di call-bridge (config.json). I campi marcati richiedono
            il riavvio del componente main per avere effetto.
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={load} disabled={saving}>
          <span className="flex items-center gap-1.5">
            <RefreshCw width={13} height={13} />
            Ricarica
          </span>
        </Button>
      </div>

      {lastSave && lastSave.requiresRestart.length > 0 && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-amber-300 flex items-center gap-3">
          <span className="flex-1">
            Salvato, ma questi campi richiedono il riavvio del main:{" "}
            {lastSave.requiresRestart.join(", ")}
          </span>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => componentAction("main", "restart")}
          >
            Riavvia main
          </Button>
        </div>
      )}
      {error && <p className="text-sm text-red-400">{error}</p>}

      {grouped.map((group) => (
        <div key={group.title} className="space-y-2">
          <h2 className="text-xs font-medium text-mid-gray uppercase tracking-wide px-4">
            {group.title}
          </h2>
          <div className="bg-background border border-mid-gray/20 rounded-lg divide-y divide-mid-gray/20">
            {group.keys.map(renderField)}
          </div>
        </div>
      ))}

      {/* Barra azioni fissa quando ci sono modifiche */}
      {Object.keys(pending).length > 0 && (
        <div className="fixed bottom-4 right-6 flex gap-2 bg-background border border-mid-gray/30 rounded-lg shadow-lg p-3 items-center">
          <span className="text-sm text-text/60">
            {Object.keys(pending).length} modifiche non salvate
          </span>
          <Button variant="secondary" size="sm" onClick={discardPending} disabled={saving}>
            <span className="flex items-center gap-1">
              <Undo2 width={13} height={13} />
              Annulla
            </span>
          </Button>
          <Button size="sm" onClick={save} disabled={saving}>
            <span className="flex items-center gap-1">
              <Save width={13} height={13} />
              {saving ? "Salvataggio..." : "Salva"}
            </span>
          </Button>
        </div>
      )}
    </div>
  );
};
