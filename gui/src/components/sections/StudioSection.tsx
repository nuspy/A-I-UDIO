import React, { useCallback, useEffect, useState } from "react";
import { Clapperboard, Play, Square, Video } from "lucide-react";
import { AudioPlayer } from "../ui/AudioPlayer";
import { Button } from "../ui/Button";
import { Select } from "../ui/Select";
import { Textarea } from "../ui/Textarea";
import { useStatusStore } from "@/stores/statusStore";
import {
  type Persona,
  avatarSpeak,
  avatarStart,
  avatarStop,
  getAvatarState,
  getPersonas,
} from "@/lib/api/bridgeApi";
import { ttsTest, wavUrlFromBase64 } from "@/lib/api/handyApi";
import { VirtualCamPreview } from "../VirtualCamPreview";

/**
 * Studio TTS+video: componi un testo, scegli l'identità e falla parlare
 * sull'avatar (lipsync nella finestra del worker / webcam virtuale), oppure
 * ascolta solo l'audio della voce senza avviare il video.
 */
export const StudioSection: React.FC = () => {
  const bridgeReachable = useStatusStore((s) => s.bridgeReachable);
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [selected, setSelected] = useState("");
  const [text, setText] = useState(
    "Ciao! Sono l'avatar del Control Center: questo è un test di sintesi con video.",
  );
  const [avatar, setAvatar] = useState<{ running: boolean; persona: string | null }>({
    running: false,
    persona: null,
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lastSpeak, setLastSpeak] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!bridgeReachable) return;
    try {
      const [p, a] = await Promise.all([getPersonas(), getAvatarState()]);
      setPersonas(p.personas);
      setAvatar(a);
      if (!selected && a.persona) setSelected(a.persona);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [bridgeReachable, selected]);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 4000);
    return () => clearInterval(t);
  }, [refresh]);

  const persona = personas.find((p) => p.name === selected);
  const avatarReady = avatar.running && avatar.persona === selected;

  const run = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label);
    setError(null);
    try {
      await fn();
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const speak = () =>
    run("speak", async () => {
      // Avvio automatico: se l'avatar e' spento (o attivo con un'altra
      // identita') lo si porta sull'identita' scelta prima di parlare.
      // La PRIMA preparazione di un clip richiede minuti (poi e' in cache).
      if (!avatarReady) {
        setLastSpeak(null);
        await avatarStart(selected);
      }
      const res = await avatarSpeak(text);
      setLastSpeak(
        `Parlato con voce ${res.voice ?? "?"} (${Math.round((res.duration_ms ?? 0) / 100) / 10}s).`,
      );
    });

  return (
    <div className="max-w-3xl w-full mx-auto space-y-6">
      <div>
        <h1 className="text-xl font-semibold mb-2">Studio TTS + video</h1>
        <p className="text-sm text-text/60">
          Prova le identità: scrivi un testo e falle parlare con il loro
          video (lipsync MuseTalk). Il video esce direttamente sulla webcam
          virtuale "OBS Virtual Camera" — non serve aprire OBS, né questa app
          mostra il video.
        </p>
      </div>

      {!bridgeReachable && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-400">
          Control server non raggiungibile.
        </div>
      )}

      <div className="rounded-lg border border-mid-gray/20 p-4 space-y-3">
        <div className="flex items-center gap-2">
          <Select
            className="w-64"
            value={selected}
            onChange={setSelected}
            placeholder="Scegli identità..."
            options={personas.map((p) => ({
              value: p.name,
              label: `${p.name}${p.voice?.voice ? ` — ${p.voice.voice}` : ""}`,
            }))}
            disabled={busy !== null}
          />
          {avatarReady ? (
            <Button
              variant="danger"
              size="sm"
              onClick={() => run("stop", avatarStop)}
              disabled={busy !== null}
            >
              <span className="flex items-center gap-1">
                <Square width={12} height={12} fill="currentColor" />
                Ferma avatar
              </span>
            </Button>
          ) : (
            <Button
              variant="primary-soft"
              size="sm"
              onClick={() => run("start", () => avatarStart(selected))}
              disabled={busy !== null || !selected || (persona?.clip_count ?? 0) === 0}
            >
              <span className="flex items-center gap-1">
                <Video width={12} height={12} />
                {busy === "start"
                  ? "Preparazione clip (anche minuti)..."
                  : "Avvia avatar"}
              </span>
            </Button>
          )}
          {avatar.running && (
            <span className="text-xs text-green-400 ms-auto">
              avatar attivo: {avatar.persona}
            </span>
          )}
        </div>

        <Textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={4}
          placeholder="Testo da far pronunciare..."
        />

        <div className="flex items-center gap-3">
          <Button
            onClick={speak}
            disabled={
              busy !== null ||
              !selected ||
              !text.trim() ||
              (persona?.clip_count ?? 0) === 0
            }
            title={
              (persona?.clip_count ?? 0) === 0 && selected
                ? "L'identità non ha clip video: caricane uno in Identità"
                : undefined
            }
          >
            <span className="flex items-center gap-1.5">
              <Clapperboard width={14} height={14} />
              {busy === "speak"
                ? avatarReady
                  ? "Sintesi in corso..."
                  : "Avvio avatar (prima volta: anche minuti)..."
                : "Parla con video"}
            </span>
          </Button>

          {/* Solo audio: sintesi diretta con la voce dell'identità, senza worker */}
          <div className="flex items-center gap-2 flex-1">
            <span className="text-xs text-text/50">solo audio:</span>
            <AudioPlayer
              className="flex-1"
              onLoadRequest={async () => {
                if (!text.trim()) return null;
                try {
                  const res = await ttsTest(text, {
                    voice: persona?.voice?.voice,
                  });
                  return wavUrlFromBase64(res.audio_b64);
                } catch (e) {
                  setError(e instanceof Error ? e.message : String(e));
                  return null;
                }
              }}
            />
          </div>
        </div>

        {lastSpeak && <p className="text-xs text-green-400">{lastSpeak}</p>}
        {error && <p className="text-sm text-red-400">{error}</p>}
      </div>

      {/* Anteprima live: cio' che Meet/Zoom/Teams vedono dalla camera virtuale */}
      <VirtualCamPreview active={avatar.running} />

      <div className="rounded-lg border border-mid-gray/20 p-4 text-sm text-text/60 flex items-start gap-2">
        <Play width={14} height={14} className="mt-0.5 shrink-0 text-logo-primary" />
        <p>
          Come funziona: scegli l'identità, scrivi il testo e premi{" "}
          <b>"Parla con video"</b> — l'avatar si avvia da solo e il video
          compare nell'anteprima qui sotto (la <b>prima volta</b> per ogni
          clip c'è una preparazione che può durare minuti: estrazione frame,
          landmark del volto, latenti; poi resta in cache ed è questione di
          secondi). In una videocall basta selezionare{" "}
          <b>"OBS Virtual Camera"</b> come webcam in Meet/Zoom/Teams: il
          worker pubblica i frame direttamente sulla camera virtuale, OBS non
          serve. Per il copilota con avatar: Impostazioni → avatar_enabled +
          avatar_persona, poi attiva il copilota.
        </p>
      </div>
    </div>
  );
};
