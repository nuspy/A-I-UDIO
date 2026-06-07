"""Voice gateway per l'app Android (Task #20).

WebSocket server che fa da ponte tra l'app remota (raggiungibile via Tailscale
o qualsiasi rete) e Handy/Hermes. Replica il comportamento di Shift+F1 ma con
l'audio che arriva/parte dall'app invece che dal mic/casse del PC.

UN TURNO PER VOLTA (sia "hold" sia "continua"):
  app -> audio (frame PCM16) -> [STT Handy] -> testo utente
       -> [Hermes] -> testo risposta (streaming)
       -> [TTS Handy] -> audio risposta (streaming)
  -> rimanda all'app: transcript (tuo testo), reply (testo a pezzi), audio.

Protocollo (JSON testo + frame binari):
  app->gw  {"type":"auth","token":"..."}
  app->gw  {"type":"start","mode":"hold"|"continuous","lang":"it",
            "voice":"im_nicola","sample_rate":16000}
  app->gw  <frame binari int16 LE mono @ sample_rate>   (audio del turno)
  app->gw  {"type":"end"}                # SOLO modalita' hold (pulsante rilasciato)
                                          # in "continuous" il turno si chiude
                                          # da solo sulla pausa (VAD lato Handy)
  gw->app  {"type":"transcript","text":"..."}      # cosa hai detto
  gw->app  {"type":"reply","chunk":"..."}          # risposta di Hermes, a pezzi
  gw->app  {"type":"audio_start","sample_rate":24000}
  gw->app  <frame binari int16 LE mono>            # audio della risposta
  gw->app  {"type":"audio_end"}
  gw->app  {"type":"done"}                          # turno finito (pronto al prossimo)
  gw->app  {"type":"error","message":"..."}
"""
from __future__ import annotations

import json
import logging
import queue
import time
from collections.abc import Iterator

import numpy as np

from .config import Config
from .stt_client import HandySttClient
from .tts_client import HandyTtsClient

log = logging.getLogger("callbridge.gateway")

STT_RATE = 16000


def _pcm16_to_f32(raw: bytes) -> np.ndarray:
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def _f32_to_pcm16(samples: np.ndarray) -> bytes:
    clipped = np.clip(samples, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def _make_brain(cfg: Config):
    """Crea il 'cervello' (stesso di F1): ACP full agent, HTTP o stub."""
    if cfg.acp_enabled:
        from .acp_client import AcpAgentClient
        log.info("Gateway: cervello = agente completo via ACP")
        return AcpAgentClient(cfg)
    if cfg.hermes_mode == "http":
        from .hermes_client import HermesClient
        log.info("Gateway: cervello = Hermes HTTP (%s)", cfg.hermes_base_url)
        return HermesClient(cfg)
    from .stubs import StubHermes
    log.info("Gateway: cervello = stub (eco locale)")
    return StubHermes()


def _respond_stream(brain, text: str, cfg: Config) -> Iterator[str]:
    """Yielda i chunk di risposta dal cervello, qualunque sia il suo tipo."""
    from .hermes_client import HermesClient, HermesSession
    if isinstance(brain, HermesClient):
        import uuid
        sid = f"app-{uuid.uuid4().hex[:12]}"
        brain.notify_outgoing(sid, "(app)", cfg.default_voice, cfg.default_lang)
        session = HermesSession(brain, sid, "OUTGOING")
        try:
            yield from session.respond(text)
        finally:
            session.end()
    else:
        # AcpAgentClient / StubHermes: respond(text) -> Iterator[str]
        yield from brain.respond(text)


class _Connection:
    """Gestisce una connessione app: piu' turni in sequenza."""

    def __init__(self, ws, cfg: Config, brain) -> None:
        self.ws = ws
        self.cfg = cfg
        self.brain = brain
        self.stt: HandySttClient | None = None
        self.tts: HandyTtsClient | None = None

    def _send_json(self, obj: dict) -> None:
        self.ws.send(json.dumps(obj))

    def run(self) -> None:
        # 1) autenticazione
        if not self._authenticate():
            return
        # 2) assicura modelli TTS caricati in Handy
        try:
            import requests
            requests.post(self.cfg.handy_base_url() + "/models/load",
                          json={"tts": True}, timeout=180)
        except Exception as e:  # noqa: BLE001
            log.warning("Gateway: preload modelli fallito: %s", e)
        # 3) apri STT/TTS verso Handy (riusati per tutti i turni)
        self.stt = HandySttClient(self.cfg.handy_stt_url())
        self.tts = HandyTtsClient(self.cfg.handy_tts_url())
        try:
            self.stt.start()
            self.tts.start()
        except (TimeoutError, OSError) as e:
            self._send_json({"type": "error", "message": f"Handy non raggiungibile: {e}"})
            self._close()
            return
        self._send_json({"type": "ready"})
        log.info("Gateway: connessione app pronta")

        # 4) ciclo dei turni
        try:
            while True:
                start = self._wait_start()
                if start is None:
                    break  # connessione chiusa
                self._do_turn(start)
        except Exception as e:  # noqa: BLE001 - connessione chiusa o errore
            log.info("Gateway: connessione terminata (%s)", e)
        finally:
            self._close()

    def _authenticate(self) -> bool:
        try:
            raw = self.ws.recv(timeout=10)
        except Exception:  # noqa: BLE001
            return False
        try:
            msg = json.loads(raw)
        except Exception:  # noqa: BLE001
            msg = {}
        if msg.get("type") == "auth" and msg.get("token") == self.cfg.gateway_auth_token:
            self._send_json({"type": "auth_ok"})
            return True
        self._send_json({"type": "error", "message": "auth fallita"})
        return False

    def _wait_start(self) -> dict | None:
        """Attende un messaggio {start}; None se la connessione si chiude."""
        while True:
            try:
                raw = self.ws.recv()
            except Exception:  # noqa: BLE001 - chiusura
                return None
            if isinstance(raw, (bytes, bytearray)):
                continue  # audio fuori turno: ignora
            try:
                msg = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            if msg.get("type") == "start":
                return msg
            if msg.get("type") == "close":
                return None

    def _do_turn(self, start: dict) -> None:
        mode = start.get("mode", "hold")
        lang = start.get("lang") or self.cfg.default_lang
        voice = start.get("voice") or self.cfg.default_voice
        in_rate = int(start.get("sample_rate") or STT_RATE)
        self.tts.configure(voice=voice, lang=lang)
        # svuota eventuali enunciati STT residui dal turno precedente
        try:
            while True:
                self.stt.utterances.get_nowait()
        except queue.Empty:
            pass

        # 1) raccogli audio fino a fine turno
        utterance = self._capture_utterance(mode, in_rate)
        if not utterance:
            self._send_json({"type": "transcript", "text": ""})
            self._send_json({"type": "done"})
            return
        self._send_json({"type": "transcript", "text": utterance})

        # 2) Hermes (streaming) -> TTS + invio testo risposta
        from .audio_hfp import resample
        try:
            for chunk in _respond_stream(self.brain, utterance, self.cfg):
                if chunk:
                    self._send_json({"type": "reply", "chunk": chunk})
                    self.tts.send_text(chunk)
            self.tts.flush()
        except Exception as e:  # noqa: BLE001 - errore lato Hermes
            log.error("Gateway: Hermes ha fallito: %s", e)
            self._send_json({"type": "error", "message": f"Hermes: {e}"})

        # 3) ricevi audio TTS e inoltralo all'app (fino a ~quiet di silenzio)
        last = time.time()
        sent_any = False
        while time.time() - last < 4.0:
            try:
                seg = self.tts.audio.get(timeout=0.5)
            except queue.Empty:
                if sent_any:
                    break
                continue
            sent_any = True
            last = time.time()
            self._send_json({"type": "audio_start", "sample_rate": seg.sample_rate})
            self.ws.send(_f32_to_pcm16(seg.samples))
            self._send_json({"type": "audio_end"})

        self._send_json({"type": "done"})

    def _capture_utterance(self, mode: str, in_rate: int) -> str:
        """Riceve i frame audio dall'app e ritorna l'enunciato trascritto.

        hold       -> fino al messaggio {end} (pulsante rilasciato)
        continuous -> fino al primo enunciato finalizzato dallo STT (pausa/VAD)
        """
        from .audio_hfp import resample
        deadline = time.time() + 60.0  # tetto di sicurezza per un turno
        ended = False
        while time.time() < deadline:
            # continuous: se lo STT ha gia' finalizzato un enunciato, turno chiuso
            if mode == "continuous":
                try:
                    first = self.stt.utterances.get_nowait()
                    return self._coalesce(first)
                except queue.Empty:
                    pass
            try:
                raw = self.ws.recv(timeout=0.2)
            except TimeoutError:
                if ended:
                    break
                continue
            except Exception:  # noqa: BLE001 - chiusura
                break
            if isinstance(raw, (bytes, bytearray)):
                samples = _pcm16_to_f32(bytes(raw))
                if in_rate != STT_RATE:
                    samples = resample(samples, in_rate, STT_RATE)
                self.stt.send_audio(samples)
                continue
            # messaggio JSON
            try:
                msg = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            if msg.get("type") == "end":
                ended = True
                # invia un po' di silenzio per innescare la finalizzazione VAD
                self.stt.send_audio(np.zeros(STT_RATE // 2, dtype=np.float32))
        # raccogli l'enunciato finalizzato (con coalescing dei segmenti vicini)
        try:
            first = self.stt.utterances.get(timeout=3.0)
        except queue.Empty:
            return ""
        return self._coalesce(first)

    def _coalesce(self, first: str) -> str:
        """Unisce eventuali segmenti ravvicinati in un solo enunciato."""
        text = first
        pause = self.cfg.ptt_turn_pause_s
        while True:
            try:
                more = self.stt.utterances.get(timeout=pause)
                text = f"{text} {more}".strip()
            except queue.Empty:
                break
        return text

    def _close(self) -> None:
        if self.stt is not None:
            self.stt.close()
        if self.tts is not None:
            self.tts.close()


def run_gateway(cfg: Config) -> None:
    """Avvia il voice gateway WebSocket (bloccante)."""
    from websockets.sync.server import serve

    brain = _make_brain(cfg)

    def handler(ws):
        try:
            _Connection(ws, cfg, brain).run()
        except Exception as e:  # noqa: BLE001 - non far cadere il server
            log.error("Gateway: errore connessione: %s", e)

    log.info("Voice gateway in ascolto su ws://%s:%d", cfg.gateway_host, cfg.gateway_port)
    with serve(handler, cfg.gateway_host, cfg.gateway_port, max_size=None) as server:
        server.serve_forever()
