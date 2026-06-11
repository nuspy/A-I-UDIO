import React, { useEffect, useState } from "react";
import { Phone, PhoneOff, RefreshCw } from "lucide-react";
import { Button } from "../ui/Button";
import { Input } from "../ui/Input";
import { Select } from "../ui/Select";
import { useStatusStore } from "@/stores/statusStore";
import {
  getModelsAvailable,
  getStatus,
  getTransport,
  hangup,
  placeCall,
  prepare,
} from "@/lib/api/bridgeApi";

interface VoiceOption {
  voice: string;
  lang: string;
  language: string;
}

export const CallsSection: React.FC = () => {
  const bridgeReachable = useStatusStore((s) => s.bridgeReachable);
  const [number, setNumber] = useState("");
  const [voice, setVoice] = useState("");
  const [lang, setLang] = useState("it");
  const [transportMode, setTransportMode] = useState("");
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  const [transport, setTransport] = useState<{ selected: string | null; mode: string } | null>(null);
  const [phone, setPhone] = useState<{ state?: string; number?: string | null } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Voci disponibili + trasporto al mount; stato telefono in polling leggero.
  useEffect(() => {
    if (!bridgeReachable) return;
    getModelsAvailable()
      .then((m) => setVoices(m?.tts?.voices ?? m?.voices ?? []))
      .catch(() => {});
    getTransport().then(setTransport).catch(() => {});
    const t = setInterval(() => {
      getStatus()
        .then((s) => setPhone(s.phone ?? null))
        .catch(() => setPhone(null));
    }, 2000);
    return () => clearInterval(t);
  }, [bridgeReachable]);

  const refreshTransport = async () => {
    setBusy("transport");
    try {
      setTransport(await getTransport(true));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const call = async () => {
    if (!number.trim()) {
      setError("Inserisci il numero da chiamare.");
      return;
    }
    setBusy("call");
    setError(null);
    try {
      await prepare(true);
      await placeCall({
        number: number.trim(),
        voice: voice || undefined,
        lang: lang || undefined,
        transport: transportMode || undefined,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const doHangup = async () => {
    setBusy("hangup");
    setError(null);
    try {
      await hangup();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const inCall = phone?.state === "OFFHOOK" || phone?.state === "RINGING";

  return (
    <div className="max-w-3xl w-full mx-auto space-y-6">
      <div>
        <h1 className="text-xl font-semibold mb-2">Chiamate esterne</h1>
        <p className="text-sm text-text/60">
          Chiamata in uscita con l'agente al telefono. Il trasporto viene
          scelto automaticamente: modem GSM (preferito) o telefono Android.
        </p>
      </div>

      {/* Trasporto */}
      <div className="rounded-lg border border-mid-gray/20 p-4 flex items-center gap-3">
        <div className="flex-1 text-sm">
          <span className="text-text/60">Trasporto rilevato: </span>
          <span className="font-medium">
            {transport?.selected ?? "nessuno"}
          </span>
          <span className="text-text/40"> (modalità {transport?.mode ?? "?"})</span>
        </div>
        <Select
          value={transportMode}
          onChange={setTransportMode}
          options={[
            { value: "", label: "auto" },
            { value: "gsm", label: "forza GSM" },
            { value: "android", label: "forza Android" },
          ]}
        />
        <Button
          variant="secondary"
          size="sm"
          onClick={refreshTransport}
          disabled={busy === "transport" || !bridgeReachable}
        >
          <span className="flex items-center gap-1.5">
            <RefreshCw
              width={13}
              height={13}
              className={busy === "transport" ? "animate-spin" : ""}
            />
            Rileva
          </span>
        </Button>
      </div>

      {/* Composizione */}
      <div className="rounded-lg border border-mid-gray/20 p-4 space-y-3">
        <Input
          value={number}
          onChange={(e) => setNumber(e.target.value)}
          placeholder="Numero da chiamare, es. +39333xxxxxxx"
          disabled={inCall}
        />
        <div className="flex gap-3">
          <Select
            className="flex-1"
            value={voice}
            onChange={setVoice}
            placeholder="Voce (default config)"
            options={voices.map((v) => ({
              value: v.voice,
              label: `${v.voice} — ${v.language}`,
            }))}
          />
          <Select
            value={lang}
            onChange={setLang}
            options={[
              { value: "it", label: "italiano" },
              { value: "en-us", label: "english" },
              { value: "fr-fr", label: "français" },
              { value: "es", label: "español" },
            ]}
          />
        </div>
        <div className="flex gap-3">
          <Button
            onClick={call}
            disabled={busy !== null || !bridgeReachable || inCall}
          >
            <span className="flex items-center gap-1.5">
              <Phone width={14} height={14} />
              {busy === "call" ? "Avvio chiamata..." : "Chiama"}
            </span>
          </Button>
          <Button
            variant="danger"
            onClick={doHangup}
            disabled={busy !== null || !bridgeReachable || !inCall}
          >
            <span className="flex items-center gap-1.5">
              <PhoneOff width={14} height={14} />
              Riaggancia
            </span>
          </Button>
        </div>
      </div>

      {/* Stato telefono */}
      <div className="rounded-lg border border-mid-gray/20 p-4 flex items-center gap-3 text-sm">
        <span
          className={`inline-block w-2.5 h-2.5 rounded-full ${
            phone?.state === "OFFHOOK"
              ? "bg-green-500 animate-pulse"
              : phone?.state === "RINGING"
                ? "bg-amber-400 animate-pulse"
                : "bg-mid-gray/40"
          }`}
        />
        <span className="text-text/60">Stato telefono:</span>
        <span className="font-medium">{phone?.state ?? "sconosciuto"}</span>
        {phone?.number && <span className="text-text/60">({phone.number})</span>}
      </div>

      {error && <p className="text-sm text-red-400">{error}</p>}
    </div>
  );
};
