"""Client del worker avatar video (MuseTalk) — vedi avatar/avatar_worker.py.

L'avatar e' un processo separato (venv dedicato `musetalk-venv`) che mostra la
persona scelta in idle su una webcam virtuale (OBS) e, su richiesta, riproduce
una risposta con il labiale sincronizzato. Questo client lo avvia e gli parla
a righe JSON su stdin/stdout.

Archivio persone (`avatar/persone/<nome>/manifest.json`):
  {
    "name": "alice",
    "voice": {"engine": "chatterbox", "voice": "sara_clone"},
    "clips": ["clips/abito_blu.mp4", "clips/abito_rosso.mp4"]
  }
Il worker sceglie un clip A CASO a ogni attivazione (outfit diverso ogni
volta); la voce collegata viene letta da qui per configurare il TTS.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from pathlib import Path

from .config import Config

log = logging.getLogger("callbridge.avatar")


class AvatarClient:
    """Gestisce il processo avatar_worker e l'archivio persone."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._persona_ready = threading.Event()
        # Errore emesso dal worker durante la preparazione: sblocca start()
        # SUBITO invece di lasciarlo in attesa fino al timeout (10 min).
        self._persona_error = threading.Event()
        self.last_error: str | None = None

    # --- archivio -----------------------------------------------------------

    def avatar_root(self) -> Path:
        return Path(self.cfg.avatar_dir)

    def personas(self) -> list[str]:
        root = self.avatar_root() / "persone"
        if not root.is_dir():
            return []
        return sorted(p.name for p in root.iterdir()
                      if (p / "manifest.json").is_file())

    def manifest(self, persona: str) -> dict:
        p = self.avatar_root() / "persone" / persona / "manifest.json"
        return json.loads(p.read_text(encoding="utf-8"))

    def voice_for(self, persona: str) -> dict:
        """{"engine": "chatterbox"|"kokoro"|"piper", "voice": "..."} dal manifest."""
        try:
            return self.manifest(persona).get("voice") or {}
        except Exception as e:  # noqa: BLE001
            log.warning("Avatar: manifest di %s illeggibile: %s", persona, e)
            return {}

    # --- ciclo di vita del worker -------------------------------------------

    def start(self, persona: str) -> bool:
        """Avvia il worker (se serve) e carica la persona. Bloccante fino a
        persona pronta (la PRIMA preparazione di un clip richiede minuti).
        Su errore del worker ritorna subito False (dettaglio in last_error)."""
        with self._lock:
            self.last_error = None
            if not self._ensure_worker():
                self.last_error = self.last_error or "worker non avviabile (vedi log)"
                return False
            self._persona_ready.clear()
            self._persona_error.clear()
            pdir = str(self.avatar_root() / "persone" / persona)
            self._send({"cmd": "persona", "dir": pdir})
        deadline = self.cfg.avatar_prepare_timeout_s
        step = 0.5
        waited = 0.0
        while waited < deadline:
            if self._persona_ready.wait(timeout=step):
                return True
            if self._persona_error.is_set():
                log.error("Avatar: persona '%s' fallita: %s", persona, self.last_error)
                return False
            waited += step
        self.last_error = f"persona non pronta entro {deadline:.0f}s"
        log.error("Avatar: persona '%s' non pronta entro il timeout", persona)
        return False

    def speak_wav(self, wav_path: str) -> None:
        """Riproduce la risposta (video lip-sync + audio) — non bloccante."""
        with self._lock:
            if self._proc is None:
                log.warning("Avatar: worker non attivo, speak ignorato")
                return
            self._send({"cmd": "speak", "wav": wav_path})

    def stop(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    self._send({"cmd": "quit"})
                    self._proc.wait(timeout=5)
                except Exception:  # noqa: BLE001
                    self._proc.kill()
                self._proc = None
            self._ready.clear()
            self._persona_ready.clear()

    # --- interni --------------------------------------------------------------

    def _ensure_worker(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        root = self.avatar_root()
        python = root / "musetalk-venv" / "Scripts" / "python.exe"
        worker = root / "avatar_worker.py"
        if not python.is_file() or not worker.is_file():
            log.error("Avatar: venv o worker mancanti in %s", root)
            return False
        env = dict(os.environ)
        if self.cfg.avatar_audio_device is not None:
            env["AVATAR_AUDIO_DEVICE"] = str(self.cfg.avatar_audio_device)
        log.info("Avatar: avvio worker (caricamento modelli ~30s)...")
        self._ready.clear()
        self._proc = subprocess.Popen(
            [str(python), str(worker)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
            cwd=str(root),
        )
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._stderr_reader, daemon=True).start()
        if not self._ready.wait(timeout=180):
            log.error("Avatar: worker non pronto entro 180s")
            return False
        return True

    def _send(self, obj: dict) -> None:
        assert self._proc and self._proc.stdin
        self._proc.stdin.write(json.dumps(obj) + "\n")
        self._proc.stdin.flush()

    def _reader(self) -> None:
        proc = self._proc
        assert proc and proc.stdout
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            ev = msg.get("event")
            if ev == "ready":
                self._ready.set()
            elif ev == "persona_ready":
                log.info("Avatar: persona pronta (clip %s, %s frame)",
                         msg.get("clip"), msg.get("frames"))
                self._persona_ready.set()
            elif ev == "error":
                self.last_error = str(msg.get("message") or "errore del worker")
                self._persona_error.set()
                log.error("Avatar: %s", msg.get("message"))
            else:
                log.debug("Avatar: evento %s", msg)

    def _stderr_reader(self) -> None:
        proc = self._proc
        assert proc and proc.stderr
        for line in proc.stderr:
            log.debug("avatar[stderr] %s", line.rstrip())
