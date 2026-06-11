import React, { useCallback, useEffect, useRef, useState } from "react";
import { Film, Play, Plus, Square, Trash2, Upload, UserPlus } from "lucide-react";
import Badge from "../ui/Badge";
import { Button } from "../ui/Button";
import { Input } from "../ui/Input";
import { Select } from "../ui/Select";
import { useStatusStore } from "@/stores/statusStore";
import {
  type Persona,
  avatarStart,
  avatarStop,
  createPersona,
  deletePersona,
  deletePersonaClip,
  getAvatarState,
  getPersonas,
  updatePersona,
  uploadPersonaClip,
} from "@/lib/api/bridgeApi";
import { listClonedVoices } from "@/lib/api/handyApi";
import { VirtualCamPreview } from "../VirtualCamPreview";

/** Voci stock Kokoro proposte accanto alle clonate (subset utile). */
const STOCK_VOICES = [
  { value: "kokoro:if_sara", label: "if_sara (Kokoro, it)" },
  { value: "kokoro:im_nicola", label: "im_nicola (Kokoro, it)" },
  { value: "kokoro:af_heart", label: "af_heart (Kokoro, en)" },
  { value: "kokoro:am_michael", label: "am_michael (Kokoro, en)" },
];

const NAME_RE = /^[a-zA-Z0-9_-]+$/;

export const PersonasSection: React.FC = () => {
  const bridgeReachable = useStatusStore((s) => s.bridgeReachable);
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [clonedVoices, setClonedVoices] = useState<string[]>([]);
  const [avatar, setAvatar] = useState<{ running: boolean; persona: string | null }>({
    running: false,
    persona: null,
  });
  const [newName, setNewName] = useState("");
  const [newVoice, setNewVoice] = useState("");
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const uploadRef = useRef<HTMLInputElement>(null);
  const uploadTarget = useRef<string | null>(null);

  const refresh = useCallback(async () => {
    if (!bridgeReachable) return;
    try {
      const [p, a] = await Promise.all([getPersonas(), getAvatarState()]);
      setPersonas(p.personas);
      setAvatar(a);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
    listClonedVoices()
      .then((v) => setClonedVoices(v.map((x) => x.name)))
      .catch(() => {});
  }, [bridgeReachable]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const voiceOptions = [
    ...clonedVoices.map((v) => ({
      value: `chatterbox:${v}`,
      label: `${v} (voce clonata)`,
    })),
    ...STOCK_VOICES,
  ];

  const parseVoice = (v: string) => {
    const [engine, ...rest] = v.split(":");
    return { engine, voice: rest.join(":") };
  };

  const create = async () => {
    if (!NAME_RE.test(newName)) {
      setError("Nome non valido: usa lettere, numeri, - e _.");
      return;
    }
    setCreating(true);
    setError(null);
    try {
      await createPersona(newName, newVoice ? parseVoice(newVoice) : {});
      setNewName("");
      setNewVoice("");
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setCreating(false);
    }
  };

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

  const onClipFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    const persona = uploadTarget.current;
    if (!file || !persona) return;
    if (!file.name.toLowerCase().endsWith(".mp4")) {
      setError("Solo file .mp4.");
      return;
    }
    await run(`clip:${persona}`, () => uploadPersonaClip(persona, file));
  };

  return (
    <div className="max-w-3xl w-full mx-auto space-y-6">
      <input
        ref={uploadRef}
        type="file"
        accept=".mp4"
        className="hidden"
        onChange={onClipFile}
      />

      <div>
        <h1 className="text-xl font-semibold mb-2">Identità</h1>
        <p className="text-sm text-text/60">
          Ogni identità lega un nome, una voce (clonata o stock) e i video del
          personaggio. L'avatar la mostra sulla webcam virtuale con il labiale
          sincronizzato; ad ogni attivazione viene scelto un clip a caso.
        </p>
      </div>

      {!bridgeReachable && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-400">
          Control server non raggiungibile.
        </div>
      )}

      {/* Nuova identità */}
      <div className="rounded-lg border border-mid-gray/20 p-4 space-y-3">
        <h2 className="text-sm font-medium text-text/60 flex items-center gap-1.5">
          <UserPlus width={14} height={14} />
          Nuova identità
        </h2>
        <div className="flex gap-2">
          <Input
            className="flex-1"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Nome (lettere, numeri, - e _)"
            disabled={creating}
          />
          <Select
            value={newVoice}
            onChange={setNewVoice}
            placeholder="Voce..."
            options={voiceOptions}
            className="w-64"
          />
          <Button onClick={create} disabled={creating || !bridgeReachable}>
            <span className="flex items-center gap-1.5">
              <Plus width={14} height={14} />
              Crea
            </span>
          </Button>
        </div>
        <p className="text-xs text-text/50">
          Dopo la creazione carica almeno un video .mp4 del personaggio (mezzo
          busto, volto ben visibile).
        </p>
      </div>

      {/* Lista identità */}
      {personas.length === 0 ? (
        <p className="text-sm text-text/50">Nessuna identità. Creane una qui sopra.</p>
      ) : (
        personas.map((p) => {
          const isActive = avatar.running && avatar.persona === p.name;
          return (
            <div
              key={p.name}
              className={`rounded-lg border p-4 space-y-3 ${
                isActive ? "border-logo-primary/60 bg-logo-primary/5" : "border-mid-gray/20"
              }`}
            >
              <div className="flex items-center gap-2">
                <span className="font-medium">{p.name}</span>
                {p.voice?.voice && (
                  <Badge variant="secondary">
                    {p.voice.voice} ({p.voice.engine})
                  </Badge>
                )}
                {isActive && <Badge variant="success">avatar attivo</Badge>}
                <div className="ms-auto flex gap-1.5">
                  {isActive ? (
                    <Button
                      variant="danger"
                      size="sm"
                      onClick={() => run(`stop:${p.name}`, avatarStop)}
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
                      onClick={() => run(`start:${p.name}`, () => avatarStart(p.name))}
                      disabled={busy !== null || p.clip_count === 0}
                      title={
                        p.clip_count === 0
                          ? "Carica prima almeno un clip video"
                          : undefined
                      }
                    >
                      <span className="flex items-center gap-1">
                        <Play width={12} height={12} fill="currentColor" />
                        {busy === `start:${p.name}`
                          ? "Preparazione..."
                          : "Avvia avatar"}
                      </span>
                    </Button>
                  )}
                  <Button
                    variant="danger-ghost"
                    size="sm"
                    disabled={busy !== null || isActive}
                    onClick={() => {
                      if (window.confirm(`Eliminare l'identità "${p.name}" e i suoi video?`)) {
                        run(`del:${p.name}`, () => deletePersona(p.name));
                      }
                    }}
                    aria-label="Elimina identità"
                  >
                    <Trash2 width={14} height={14} />
                  </Button>
                </div>
              </div>

              {/* Voce assegnata */}
              <div className="flex items-center gap-2 text-sm">
                <span className="text-text/60">Voce:</span>
                <Select
                  value={
                    p.voice?.engine && p.voice?.voice
                      ? `${p.voice.engine}:${p.voice.voice}`
                      : ""
                  }
                  onChange={(v) =>
                    run(`voice:${p.name}`, () =>
                      updatePersona(p.name, v ? parseVoice(v) : {}),
                    )
                  }
                  placeholder="Nessuna voce"
                  options={voiceOptions}
                  className="w-64"
                  disabled={busy !== null}
                />
              </div>

              {/* Clip video */}
              <div className="space-y-1.5">
                <div className="flex items-center gap-2">
                  <span className="text-sm text-text/60 flex items-center gap-1.5">
                    <Film width={14} height={14} />
                    Video ({p.clip_count})
                  </span>
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={busy !== null}
                    onClick={() => {
                      uploadTarget.current = p.name;
                      uploadRef.current?.click();
                    }}
                  >
                    <span className="flex items-center gap-1">
                      <Upload width={12} height={12} />
                      {busy === `clip:${p.name}` ? "Caricamento..." : "Aggiungi clip"}
                    </span>
                  </Button>
                </div>
                {p.clips.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {p.clips.map((c) => {
                      const fname = c.split("/").pop() ?? c;
                      return (
                        <span
                          key={c}
                          className="inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded-full bg-mid-gray/15"
                        >
                          {fname}
                          <button
                            type="button"
                            className="text-red-400 hover:text-red-300 cursor-pointer"
                            title="Rimuovi clip"
                            disabled={busy !== null}
                            onClick={() => {
                              if (window.confirm(`Rimuovere il clip "${fname}"?`)) {
                                run(`delclip:${p.name}`, () =>
                                  deletePersonaClip(p.name, fname),
                                );
                              }
                            }}
                          >
                            ×
                          </button>
                        </span>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          );
        })
      )}

      {error && <p className="text-sm text-red-400">{error}</p>}

      {/* Anteprima live della camera virtuale quando un'identità è attiva */}
      {avatar.running && <VirtualCamPreview active={avatar.running} />}
    </div>
  );
};
