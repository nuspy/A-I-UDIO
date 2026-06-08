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
import re
import threading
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


def _normalize_audio(samples: np.ndarray) -> np.ndarray:
    """Normalizza l'audio: rimuove DC offset e normalizza ampiezza a -1/+1.
    
    Migliora la qualità della trascrizione STT eliminando rumore di fondo
    e garantendo che il segnale sia nel range corretto per il modello.
    """
    # Rimuovi DC offset (media)
    samples = samples - np.mean(samples)
    
    # Normalizza ampiezza a -1/+1
    max_val = np.max(np.abs(samples))
    if max_val > 0.01:  # Evita divisione per zero se audio troppo silenzioso
        samples = samples / max_val
    else:
        # Se l'audio è quasi muto, restituisci array zero
        return samples * 0.5
    
    return samples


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


# Tag che Hermes inserisce nel testo per allegare media: [[media:image:SRC]]
# o [[media:video:SRC]] dove SRC e' un path locale/WSL o un URL.
_MEDIA_RE = re.compile(r"\[\[media:(image|video):([^\]]+)\]\]", re.IGNORECASE)


class _ReplyFilter:
    """Estrae i tag media dal flusso di risposta e restituisce il testo 'pulito'
    da leggere/mostrare, tenendo da parte eventuali tag ancora incompleti."""

    def __init__(self) -> None:
        self.buf = ""

    def feed(self, chunk: str):
        self.buf += chunk
        media = []
        while True:
            m = _MEDIA_RE.search(self.buf)
            if not m:
                break
            media.append((m.group(1).lower(), m.group(2).strip()))
            self.buf = self.buf[: m.start()] + self.buf[m.end():]
        open_idx = self.buf.rfind("[[")
        if open_idx != -1 and "]]" not in self.buf[open_idx:]:
            safe, self.buf = self.buf[:open_idx], self.buf[open_idx:]
        else:
            safe, self.buf = self.buf, ""
        return safe, media

    def flush(self):
        text, self.buf = self.buf, ""
        media = [(m.group(1).lower(), m.group(2).strip()) for m in _MEDIA_RE.finditer(text)]
        return _MEDIA_RE.sub("", text), media


class _Connection:
    """Gestisce una connessione app: piu' turni in sequenza."""

    def __init__(self, ws, cfg: Config, brain) -> None:
        self.ws = ws
        self.cfg = cfg
        self.brain = brain
        self.stt: HandySttClient | None = None
        self.tts: HandyTtsClient | None = None
        self._pending_image: str | None = None  # immagine allegata dall'app

    def _send_json(self, obj: dict) -> None:
        self.ws.send(json.dumps(obj))

    def _handle_image_msg(self, msg: dict) -> None:
        """Salva un'immagine inviata dall'app; sara' allegata al prossimo enunciato."""
        from . import media as media_mod
        data = msg.get("data")
        if not data:
            return
        try:
            self._pending_image = media_mod.save_incoming_image(
                data, msg.get("mime", "image/jpeg"))
            log.info("Gateway: immagine allegata ricevuta (%s)", self._pending_image)
        except Exception as e:  # noqa: BLE001
            log.warning("Gateway: immagine non salvata: %s", e)

    def _with_attachment(self, utterance: str) -> str:
        """Antepone all'enunciato il riferimento a un'immagine allegata dall'app."""
        if self._pending_image:
            note = f"[L'utente ha allegato un'immagine: {self._pending_image}]\n"
            self._pending_image = None
            return note + utterance
        return utterance

    def _emit_media(self, kind: str, src: str) -> None:
        """Manda all'app un media generato da Hermes (via URL del media server)."""
        from . import media as media_mod
        if src.startswith(("http://", "https://")):
            self._send_json({"type": "media", "kind": kind, "url": src})
            return
        token = media_mod.register_file(src)
        if token:
            self._send_json({"type": "media", "kind": kind,
                             "token": token, "port": self.cfg.gateway_media_port})
        else:
            log.warning("Gateway: media non trovato: %s", src)

    def _stream_reply(self, utterance: str, bargein=None) -> None:
        """Hermes -> filtro tag media -> testo all'app + TTS; media -> URL all'app."""
        rf = _ReplyFilter()
        try:
            for chunk in _respond_stream(self.brain, self._with_attachment(utterance), self.cfg):
                if bargein and bargein():
                    return
                safe, media = rf.feed(chunk)
                for kind, src in media:
                    self._emit_media(kind, src)
                if safe:
                    self._send_json({"type": "reply", "chunk": safe})
                    self.tts.send_text(safe)
            safe, media = rf.flush()
            for kind, src in media:
                self._emit_media(kind, src)
            if safe:
                self._send_json({"type": "reply", "chunk": safe})
                self.tts.send_text(safe)
            self.tts.flush()
        except Exception as e:  # noqa: BLE001 - errore lato Hermes
            log.error("Gateway: Hermes ha fallito: %s", e)
            self._send_json({"type": "error", "message": f"Hermes: {e}"})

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

        # 4) ciclo dei turni / sessioni
        try:
            while True:
                start = self._wait_start()
                if start is None:
                    break  # connessione chiusa
                if start.get("duplex"):
                    self._do_duplex_session(start)  # auricolare/bluetooth: full-duplex
                else:
                    self._do_turn(start)            # viva voce: a turni (hold/continuous)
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
        """Viva voce: un turno alla volta (hold = fino a {end}; continuous = fino a pausa)."""
        mode = start.get("mode", "hold")
        lang = start.get("lang") or self.cfg.default_lang
        voice = start.get("voice") or self.cfg.default_voice
        in_rate = int(start.get("sample_rate") or STT_RATE)
        self.tts.configure(voice=voice, lang=lang)
        self._drain_stt()

        # 1) raccogli audio fino a fine turno (testo COMPLETO, non solo le prime parole)
        utterance = self._capture_utterance(mode, in_rate)
        if not utterance:
            self._send_json({"type": "transcript", "text": ""})
            self._send_json({"type": "done"})
            return
        self._send_json({"type": "transcript", "text": utterance})

        # 2) Hermes (streaming) -> testo+media all'app + TTS
        self._stream_reply(utterance)

        # 3) inoltra TUTTO l'audio TTS (fino a fine sintesi, non solo l'inizio)
        self._forward_tts_audio()
        self._send_json({"type": "done"})

    def _do_duplex_session(self, start: dict) -> None:
        """Auricolare/Bluetooth: sessione full-duplex (parla e ascolta insieme).

        Un thread riceve l'audio dall'app e lo passa allo STT in continuo; il
        loop principale, a ogni enunciato finalizzato, interroga Hermes e
        rimanda testo+audio. Nessun mute durante il TTS (no eco con auricolare/BT).
        Barge-in: se l'utente riparla mentre l'assistente risponde, si interrompe.
        Termina su {stop}/{close} dall'app.
        """
        from .audio_hfp import resample

        lang = start.get("lang") or self.cfg.default_lang
        voice = start.get("voice") or self.cfg.default_voice
        in_rate = int(start.get("sample_rate") or STT_RATE)
        self.tts.configure(voice=voice, lang=lang)
        self._drain_stt()
        stop = threading.Event()

        def _receiver() -> None:
            while not stop.is_set():
                try:
                    raw = self.ws.recv(timeout=0.4)
                except TimeoutError:
                    continue
                except Exception:  # noqa: BLE001 - chiusura
                    stop.set()
                    break
                if isinstance(raw, (bytes, bytearray)):
                    samples = _pcm16_to_f32(bytes(raw))
                    if in_rate != STT_RATE:
                        samples = resample(samples, in_rate, STT_RATE)
                    self.stt.send_audio(samples)
                else:
                    try:
                        msg = json.loads(raw)
                    except Exception:  # noqa: BLE001
                        continue
                    if msg.get("type") in ("stop", "close"):
                        stop.set()
                        break
                    if msg.get("type") == "image":
                        self._handle_image_msg(msg)

        rt = threading.Thread(target=_receiver, name="gw-duplex-rx", daemon=True)
        rt.start()
        self._send_json({"type": "session_started"})
        log.info("Gateway: sessione full-duplex avviata")
        try:
            while not stop.is_set():
                try:
                    first = self.stt.utterances.get(timeout=0.4)
                except queue.Empty:
                    continue
                utterance = self._coalesce(first)
                if not utterance:
                    continue
                self._send_json({"type": "transcript", "text": utterance})

                def bargein() -> bool:
                    return stop.is_set() or not self.stt.utterances.empty()

                self._stream_reply(utterance, bargein=bargein)
                self._forward_tts_audio(barge_in=bargein)
                # se interrotti da barge-in: svuota l'audio residuo e avvisa l'app;
                # altrimenti segnala la fine del turno (l'app torna "in ascolto").
                if not self.stt.utterances.empty():
                    self._drain_tts()
                    self._send_json({"type": "interrupt"})
                else:
                    self._send_json({"type": "turn_done"})
        finally:
            stop.set()
            self._send_json({"type": "done"})
            log.info("Gateway: sessione full-duplex terminata")

    def _capture_utterance(self, mode: str, in_rate: int) -> str:
        """Riceve l'audio dall'app e ritorna l'enunciato trascritto COMPLETO.

        Raccoglie TUTTI i segmenti finalizzati dallo STT fino a una pausa di
        silenzio credibile (`ptt_turn_pause_s`), non solo il primo:
          hold       -> dopo {end}, attende che lo STT finisca di trascrivere;
          continuous -> chiude il turno dopo la pausa naturale (come Shift+F1).
        
        MIGLIORAMENTO: normalizza l'audio in ingresso per migliorare la qualità
        della trascrizione STT.
        """
        from .audio_hfp import resample

        quiet = self.cfg.ptt_turn_pause_s
        no_speech_timeout = 15.0     # niente parlato: esci
        post_end_timeout = 8.0       # hold: dopo {end} ma niente trascritto
        t_start = time.monotonic()
        pieces: list[str] = []
        last_utt: float | None = None
        ended = False
        end_time: float | None = None
        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            # 1) preleva tutti gli enunciati gia' pronti
            try:
                while True:
                    t = self.stt.utterances.get_nowait()
                    if t:
                        pieces.append(t)
                        last_utt = time.monotonic()
            except queue.Empty:
                pass
            # 2) fine turno: pausa di silenzio dopo aver parlato
            if pieces and last_utt and (time.monotonic() - last_utt) >= quiet:
                break
            # 3) timeout di sicurezza se non arriva nulla
            if not pieces:
                if mode != "continuous" and ended and end_time and \
                        (time.monotonic() - end_time) >= post_end_timeout:
                    break
                if (time.monotonic() - t_start) >= no_speech_timeout:
                    break
            # 4) ricevi audio / controllo
            try:
                raw = self.ws.recv(timeout=0.2)
            except TimeoutError:
                continue
            except Exception:  # noqa: BLE001 - chiusura
                break
            if isinstance(raw, (bytes, bytearray)):
                # Converti PCM16 -> float32
                samples = _pcm16_to_f32(bytes(raw))
                # Resample a 16kHz se necessario
                if in_rate != STT_RATE:
                    samples = resample(samples, in_rate, STT_RATE)
                # Normalizza l'audio (rimuovi DC offset, normalizza ampiezza)
                samples = _normalize_audio(samples)
                self.stt.send_audio(samples)
            else:
                try:
                    msg = json.loads(raw)
                except Exception:  # noqa: BLE001
                    continue
                if msg.get("type") == "image":
                    self._handle_image_msg(msg)
                elif msg.get("type") == "end":
                    ended = True
                    end_time = time.monotonic()
                    # silenzio per innescare la finalizzazione VAD dello STT
                    self.stt.send_audio(np.zeros(STT_RATE // 2, dtype=np.float32))
        return " ".join(pieces).strip()

    def _coalesce(self, first: str) -> str:
        """Unisce i segmenti STT ravvicinati (entro ptt_turn_pause_s) in un enunciato."""
        text = first
        pause = self.cfg.ptt_turn_pause_s
        while True:
            try:
                more = self.stt.utterances.get(timeout=pause)
                if more:
                    text = f"{text} {more}".strip()
            except queue.Empty:
                break
        return text

    def _forward_tts_audio(self, barge_in=None,
                           start_timeout: float = 20.0, quiet: float = 2.0) -> None:
        """Inoltra all'app TUTTI i segmenti audio TTS fino a fine sintesi.

        Attende fino a `start_timeout` il primo segmento (Hermes + sintesi), poi
        inoltra finche' la coda resta vuota per `quiet` secondi. `barge_in` (se
        dato) e' un callable: se ritorna True si interrompe subito.
        
        MODIFICA: invia l'audio in streaming continuo invece che a segmenti,
        evitando il tempo di attesa del download file sull'app Android.
        """
        t0 = time.monotonic()
        first = None
        while time.monotonic() - t0 < start_timeout:
            if barge_in and barge_in():
                return
            try:
                first = self.tts.audio.get(timeout=0.2)
                break
            except queue.Empty:
                continue
        if first is None:
            return  # nessun audio (risposta vuota)
        
        # Invia l'audio_start una volta all'inizio dello streaming
        self._send_json({"type": "audio_start", "sample_rate": first.sample_rate})
        
        # Inoltra il primo segmento (in sotto-frame piccoli = streaming fluido)
        self._send_pcm(first.samples)
        last = time.monotonic()
        while True:
            if barge_in and barge_in():
                break
            try:
                seg = self.tts.audio.get(timeout=0.2)
                # Invia ogni segmento immediatamente (streaming continuo)
                self._send_pcm(seg.samples)
                last = time.monotonic()
            except queue.Empty:
                if time.monotonic() - last >= quiet:
                    break
        
        # Invia audio_end solo alla FINE dello streaming
        self._send_json({"type": "audio_end"})

    def _send_pcm(self, samples, chunk_bytes: int = 8192) -> None:
        """Invia PCM16 all'app in sotto-frame piccoli (~8 KB) per uno streaming
        fluido e a bassa latenza (la riproduzione parte subito, niente download)."""
        pcm = _f32_to_pcm16(samples)
        if len(pcm) <= chunk_bytes:
            self.ws.send(pcm)
            return
        for i in range(0, len(pcm), chunk_bytes):
            self.ws.send(pcm[i:i + chunk_bytes])

    def _send_audio_seg(self, seg) -> None:
        self._send_json({"type": "audio_start", "sample_rate": seg.sample_rate})
        self._send_pcm(seg.samples)
        self._send_json({"type": "audio_end"})

    def _drain_stt(self) -> None:
        try:
            while True:
                self.stt.utterances.get_nowait()
        except queue.Empty:
            pass

    def _drain_tts(self) -> None:
        try:
            while True:
                self.tts.audio.get_nowait()
        except queue.Empty:
            pass

    def _close(self) -> None:
        if self.stt is not None:
            self.stt.close()
        if self.tts is not None:
            self.tts.close()


def run_gateway(cfg: Config) -> None:
    """Avvia il voice gateway WebSocket (bloccante)."""
    from websockets.sync.server import serve

    from .media import start_media_server

    # Server HTTP per i media (immagini/video generati da Hermes).
    try:
        start_media_server(cfg.gateway_host, cfg.gateway_media_port)
    except OSError as e:  # porta occupata: i media non funzioneranno, ma la voce sì
        log.error("Media server non avviato (%s): media disabilitati", e)

    brain = _make_brain(cfg)

    def handler(ws):
        try:
            _Connection(ws, cfg, brain).run()
        except Exception as e:  # noqa: BLE001 - non far cadere il server
            log.error("Gateway: errore connessione: %s", e)

    log.info("Voice gateway in ascolto su ws://%s:%d", cfg.gateway_host, cfg.gateway_port)
    with serve(handler, cfg.gateway_host, cfg.gateway_port, max_size=None) as server:
        server.serve_forever()
