"""Client per il canale di controllo di Handy (`/models/*`).

L'orchestrator usa questo client per chiedere a Handy di caricare/scaricare i
modelli STT/TTS in VRAM e per interrogare le voci/lingue disponibili.
Lo streaming audio vero e proprio passa invece dai WebSocket (vedi
`stt_client.py` / `tts_client.py`).
"""

from __future__ import annotations

import logging

import requests

from .config import Config

log = logging.getLogger("callbridge.handy")


class HandyError(RuntimeError):
    """Errore di comunicazione col canale di controllo di Handy."""


def ensure_models_loaded(
    config: Config,
    stt_model: str | None = None,
    tts: bool = True,
    timeout: float = 180.0,
) -> bool:
    """Best-effort: chiede a Handy di caricare (o tenere caldi) i modelli.

    Ritorna False se Handy non risponde o rifiuta; sta al chiamante decidere
    se e' fatale (avvio sessione PTT) o ignorabile (keep-alive periodico).
    """
    try:
        resp = requests.post(
            f"{config.handy_base_url()}/models/load",
            json={"stt_model": stt_model, "tts": tts},
            timeout=timeout,
        )
        return resp.ok
    except requests.RequestException as e:
        log.debug("ensure_models_loaded: %s", e)
        return False


class HandyControlClient:
    """Client HTTP per gli endpoint `/models/*` di Handy."""

    def __init__(self, config: Config, timeout: float = 60.0) -> None:
        # Timeout generoso: il caricamento di un modello in VRAM puo' richiedere
        # diversi secondi (Whisper) o ~1-2s (spawn dell'helper Kokoro).
        self._base = config.handy_base_url()
        self._timeout = timeout

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        url = f"{self._base}{path}"
        try:
            resp = requests.request(method, url, json=body, timeout=self._timeout)
        except requests.RequestException as e:
            raise HandyError(f"{method} {path}: connessione a Handy fallita ({e})") from e
        try:
            data = resp.json()
        except ValueError:
            data = {"raw": resp.text}
        if not resp.ok:
            raise HandyError(f"{method} {path}: {resp.status_code} {data}")
        return data

    def models_available(self) -> dict:
        """Voci/lingue TTS disponibili + stato del modello STT."""
        return self._request("GET", "/models/available")

    def load_models(self, stt_model: str | None = None, tts: bool = True) -> dict:
        """Carica i modelli in VRAM. Ritorna {'status': 'ready'|'error', ...}."""
        log.info("Handy load: stt_model=%s tts=%s", stt_model, tts)
        return self._request("POST", "/models/load", {"stt_model": stt_model, "tts": tts})

    def unload_models(self, component: str = "all") -> dict:
        """Scarica dalla VRAM 'stt' | 'tts' | 'all'."""
        log.info("Handy unload: %s", component)
        return self._request("POST", "/models/unload", {"component": component})

    def models_status(self) -> dict:
        """Cosa e' caricato in VRAM e da quanto e' inattivo."""
        return self._request("GET", "/models/status")
