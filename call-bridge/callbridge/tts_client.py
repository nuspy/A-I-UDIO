"""Client WebSocket per lo streaming TTS di Handy (`WS /tts/stream`).

Invia il testo di risposta di Hermes a pezzi (man mano che viene generato) e
riceve l'audio sintetizzato frase per frase. Pensato per l'uso in un
orchestratore a thread: il testo si invia dal thread "cervello", i segmenti
audio si consumano dal thread che scrive l'uplink HFP.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
from dataclasses import dataclass

import numpy as np
from websocket import WebSocketApp

log = logging.getLogger("callbridge.tts")


@dataclass
class TtsSegment:
    """Un blocco di audio sintetizzato (tipicamente una frase)."""

    samples: np.ndarray  # float32 mono
    sample_rate: int


class HandyTtsClient:
    """Connessione a Handy `/tts/stream`.

    Uso tipico:
        tts = HandyTtsClient("ws://127.0.0.1:8720/tts/stream")
        tts.start()
        tts.configure(voice="if_sara", lang="it")
        tts.send_text("Ciao, ")      # man mano che Hermes genera il testo
        tts.send_text("come stai?")
        tts.flush()                  # forza la sintesi del testo bufferizzato
        seg = tts.audio.get()        # TtsSegment, dal thread dell'uplink
    """

    def __init__(self, ws_url: str, connect_timeout: float = 5.0) -> None:
        self._url = ws_url
        self._connect_timeout = connect_timeout
        self._ws: WebSocketApp | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._closed = threading.Event()
        # Segmenti audio sintetizzati, consumati dal thread dell'uplink.
        self.audio: queue.Queue[TtsSegment] = queue.Queue()
        # Sample rate dichiarato dall'ultimo "audio_start" (precede il binario).
        self._pending_rate = 24000

    def start(self) -> None:
        """Apre la connessione e attende il messaggio "ready" dal server."""
        self._ws = WebSocketApp(
            self._url,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )
        self._thread = threading.Thread(
            target=self._ws.run_forever, name="tts-ws", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(self._connect_timeout):
            raise TimeoutError(
                f"Handy TTS WS non pronto entro {self._connect_timeout}s ({self._url})"
            )

    def configure(self, voice: str = "if_sara", lang: str = "it", speed: float = 1.0) -> None:
        """Imposta voce, lingua e velocita' di sintesi."""
        self._send_json({"type": "config", "voice": voice, "lang": lang, "speed": speed})

    def send_text(self, chunk: str) -> None:
        """Invia un pezzo di testo da sintetizzare (puo' essere parziale)."""
        if chunk:
            self._send_json({"type": "text", "chunk": chunk})

    def flush(self) -> None:
        """Forza la sintesi del testo ancora bufferizzato lato Handy."""
        self._send_json({"type": "flush"})

    def end(self) -> None:
        """Sintetizza l'ultimo testo e chiude la sessione TTS."""
        self._send_json({"type": "end"})

    def close(self) -> None:
        self._closed.set()
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:  # noqa: BLE001 - chiusura best-effort
                pass

    def _send_json(self, obj: dict) -> None:
        if self._ws is None or self._closed.is_set():
            return
        try:
            self._ws.send(json.dumps(obj))  # frame di testo
        except Exception as e:  # noqa: BLE001 - la connessione puo' cadere
            log.warning("invio '%s' fallito: %s", obj.get("type"), e)

    # --- callback di WebSocketApp ----------------------------------------

    def _on_open(self, _ws: WebSocketApp) -> None:
        log.info("TTS WS connesso a %s", self._url)

    def _on_message(self, _ws: WebSocketApp, message: str | bytes) -> None:
        # I frame binari sono PCM f32 LE mono della frase appena sintetizzata.
        if isinstance(message, (bytes, bytearray)):
            samples = np.frombuffer(message, dtype="<f4").copy()
            self.audio.put(TtsSegment(samples=samples, sample_rate=self._pending_rate))
            return

        try:
            msg = json.loads(message)
        except json.JSONDecodeError:
            log.warning("TTS WS: JSON non valido: %s", message)
            return

        mtype = msg.get("type")
        if mtype == "ready":
            self._ready.set()
        elif mtype == "audio_start":
            # Precede il frame binario: memorizza il sample rate dichiarato.
            self._pending_rate = int(msg.get("sample_rate", 24000))
        elif mtype == "audio_end":
            pass  # il binario corrispondente e' gia' stato accodato
        elif mtype == "error":
            log.error("TTS WS: errore dal server: %s", msg.get("message"))
        else:
            log.debug("TTS WS: messaggio non gestito: %s", msg)

    def _on_error(self, _ws: WebSocketApp, error: object) -> None:
        log.error("TTS WS: errore di connessione: %s", error)

    def _on_close(self, _ws: WebSocketApp, status_code: object, reason: object) -> None:
        self._closed.set()
        log.info("TTS WS chiuso (code=%s reason=%s)", status_code, reason)
