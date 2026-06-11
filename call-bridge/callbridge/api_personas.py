"""Blueprint /personas/* e /avatar/* — identita' video e worker MuseTalk.

Gestione dell'archivio persone (`avatar/persone/<nome>/manifest.json` +
clip video) e del worker avatar dalla GUI:

  GET    /personas                      elenco con manifest e conteggio clip
  POST   /personas                      {"name", "voice": {engine, voice}}
  PUT    /personas/<name>               aggiorna il manifest (voice e/o name)
  DELETE /personas/<name>               rimuove la persona (409 se attiva)
  POST   /personas/<name>/clips         upload multipart di un mp4
  DELETE /personas/<name>/clips/<file>  rimuove un clip
  POST   /avatar/start                  {"persona"} (bloccante, anche minuti)
  POST   /avatar/stop
  GET    /avatar/state                  -> {"running", "persona"}
  POST   /avatar/speak                  {"text", "voice"?, "lang"?} — sintesi
                                        via Handy POST /tts/test + lipsync

NB: il copilota crea un proprio AvatarClient quando si attiva con una persona
configurata; evitare di tenere l'avatar della GUI avviato durante una sessione
copilota con avatar (due worker = doppia VRAM).
"""
from __future__ import annotations

import base64
import json
import logging
import re
import shutil
import tempfile
import threading
from pathlib import Path

import requests
from flask import Blueprint, current_app, jsonify, request

from .avatar_client import AvatarClient

log = logging.getLogger("callbridge.api.personas")

bp = Blueprint("personas", __name__)

_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]+$")
_CLIP_RE = re.compile(r"^[a-zA-Z0-9_. -]+\.mp4$")

# AvatarClient della GUI: uno per processo, creato pigramente e protetto da
# lock (start/stop/speak arrivano da thread Flask diversi).
_avatar_lock = threading.Lock()


def _cfg():
    return current_app.config["CB_CONFIG"]


def _avatar() -> AvatarClient:
    app = current_app
    with _avatar_lock:
        client = app.config.get("CB_AVATAR")
        if client is None:
            client = AvatarClient(_cfg())
            app.config["CB_AVATAR"] = client
        return client


def _personas_root() -> Path:
    return Path(_cfg().avatar_dir) / "persone"


def _persona_dir(name: str) -> Path | None:
    if not _NAME_RE.match(name):
        return None
    return _personas_root() / name


def _read_manifest(pdir: Path) -> dict:
    return json.loads((pdir / "manifest.json").read_text(encoding="utf-8"))


def _write_manifest(pdir: Path, manifest: dict) -> None:
    (pdir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


@bp.get("/personas")
def personas_list():
    out = []
    root = _personas_root()
    if root.is_dir():
        for p in sorted(root.iterdir()):
            mpath = p / "manifest.json"
            if not mpath.is_file():
                continue
            try:
                m = json.loads(mpath.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                log.warning("Persona %s: manifest illeggibile: %s", p.name, e)
                continue
            clips = m.get("clips") or []
            out.append({
                "name": p.name,
                "voice": m.get("voice") or {},
                "clips": clips,
                "clip_count": len(clips),
            })
    return jsonify({"personas": out})


@bp.post("/personas")
def personas_create():
    body = request.get_json(silent=True) or {}
    name = (body.get("name") or "").strip()
    pdir = _persona_dir(name)
    if pdir is None:
        return jsonify({"error": "nome non valido (lettere, numeri, - e _)"}), 400
    if pdir.exists():
        return jsonify({"error": f"persona '{name}' gia' esistente"}), 409
    voice = body.get("voice") or {}
    (pdir / "clips").mkdir(parents=True)
    _write_manifest(pdir, {"name": name, "voice": voice, "clips": []})
    log.info("Persona creata: %s", name)
    return jsonify({"status": "ok", "name": name}), 201


@bp.put("/personas/<name>")
def personas_update(name: str):
    pdir = _persona_dir(name)
    if pdir is None or not (pdir / "manifest.json").is_file():
        return jsonify({"error": "persona non trovata"}), 404
    body = request.get_json(silent=True) or {}
    manifest = _read_manifest(pdir)
    if "voice" in body:
        manifest["voice"] = body["voice"] or {}
    _write_manifest(pdir, manifest)
    return jsonify({"status": "ok", "manifest": manifest})


@bp.delete("/personas/<name>")
def personas_delete(name: str):
    pdir = _persona_dir(name)
    if pdir is None or not pdir.is_dir():
        return jsonify({"error": "persona non trovata"}), 404
    avatar = current_app.config.get("CB_AVATAR")
    active = getattr(avatar, "_active_persona", None) if avatar else None
    if active == name:
        return jsonify({"error": "persona attiva sull'avatar: fermalo prima"}), 409
    shutil.rmtree(pdir)
    log.info("Persona eliminata: %s", name)
    return jsonify({"status": "ok"})


@bp.post("/personas/<name>/clips")
def personas_clip_upload(name: str):
    pdir = _persona_dir(name)
    if pdir is None or not (pdir / "manifest.json").is_file():
        return jsonify({"error": "persona non trovata"}), 404
    file = request.files.get("clip") or request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"error": "campo multipart 'clip' mancante"}), 400
    fname = Path(file.filename).name
    if not _CLIP_RE.match(fname):
        return jsonify({"error": "solo file .mp4 con nome semplice"}), 400
    (pdir / "clips").mkdir(exist_ok=True)
    dest = pdir / "clips" / fname
    file.save(dest)
    manifest = _read_manifest(pdir)
    rel = f"clips/{fname}"
    clips = manifest.setdefault("clips", [])
    if rel not in clips:
        clips.append(rel)
    _write_manifest(pdir, manifest)
    log.info("Persona %s: clip aggiunto %s (%d byte)", name, fname, dest.stat().st_size)
    return jsonify({"status": "ok", "clips": clips}), 201


@bp.delete("/personas/<name>/clips/<path:clip>")
def personas_clip_delete(name: str, clip: str):
    pdir = _persona_dir(name)
    if pdir is None or not (pdir / "manifest.json").is_file():
        return jsonify({"error": "persona non trovata"}), 404
    fname = Path(clip).name  # niente traversal
    target = pdir / "clips" / fname
    if not target.is_file():
        return jsonify({"error": "clip non trovato"}), 404
    target.unlink()
    manifest = _read_manifest(pdir)
    rel = f"clips/{fname}"
    manifest["clips"] = [c for c in manifest.get("clips", []) if c != rel]
    _write_manifest(pdir, manifest)
    return jsonify({"status": "ok", "clips": manifest["clips"]})


# --- worker avatar ----------------------------------------------------------

@bp.post("/avatar/start")
def avatar_start():
    body = request.get_json(silent=True) or {}
    persona = (body.get("persona") or "").strip()
    pdir = _persona_dir(persona)
    if pdir is None or not (pdir / "manifest.json").is_file():
        return jsonify({"error": "persona non trovata"}), 404
    avatar = _avatar()
    # Bloccante: la PRIMA preparazione di un clip richiede minuti — la GUI
    # deve usare un timeout generoso o fare polling su /avatar/state.
    ok = avatar.start(persona)
    if ok:
        avatar._active_persona = persona  # per /avatar/state e i 409
        return jsonify({"status": "ok", "persona": persona})
    return jsonify({"error": avatar.last_error
                    or "avvio avatar fallito (vedi log)"}), 502


@bp.post("/avatar/stop")
def avatar_stop():
    avatar = current_app.config.get("CB_AVATAR")
    if avatar is not None:
        avatar.stop()
        avatar._active_persona = None
    return jsonify({"status": "ok"})


@bp.get("/avatar/state")
def avatar_state():
    avatar = current_app.config.get("CB_AVATAR")
    running = bool(avatar is not None and avatar._proc is not None
                   and avatar._proc.poll() is None)
    return jsonify({
        "running": running,
        "persona": getattr(avatar, "_active_persona", None) if running else None,
    })


@bp.post("/avatar/speak")
def avatar_speak():
    """Sintetizza il testo con Handy (/tts/test) e lo fa pronunciare
    all'avatar (lipsync). E' il backend dello Studio TTS+video."""
    avatar = current_app.config.get("CB_AVATAR")
    persona = getattr(avatar, "_active_persona", None) if avatar else None
    if avatar is None or persona is None:
        return jsonify({"error": "avatar non attivo: POST /avatar/start prima"}), 409
    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    if not text:
        return jsonify({"error": "campo 'text' mancante"}), 400
    cfg = _cfg()
    voice = body.get("voice") or (avatar.voice_for(persona) or {}).get("voice")
    lang = body.get("lang") or cfg.default_lang

    try:
        resp = requests.post(
            f"{cfg.handy_base_url()}/tts/test",
            json={"text": text, "voice": voice, "lang": lang},
            timeout=300,
        )
        data = resp.json()
    except (requests.RequestException, ValueError) as e:
        return jsonify({"error": f"Handy /tts/test non raggiungibile: {e}"}), 502
    if data.get("status") != "ok":
        return jsonify({"error": data.get("message", "sintesi fallita")}), 502

    wav_dir = Path(cfg.avatar_dir) / "cache"
    wav_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=wav_dir, prefix="speak-", suffix=".wav", delete=False
    ) as f:
        f.write(base64.b64decode(data["audio_b64"]))
        wav_path = f.name
    avatar.speak_wav(wav_path)
    return jsonify({
        "status": "ok",
        "duration_ms": data.get("duration_ms"),
        "voice": data.get("voice", voice),
    })
