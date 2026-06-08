"""Sessione di streaming audio <-> STT/TTS <-> Hermes.

Modello a thread condiviso tra le telefonate (`CallSession`, vedi
orchestrator.py) e il push-to-talk (`PushToTalkSession`, vedi ptt.py):

  - downlink: audio in  -> (resample 16 kHz) -> Handy STT WebSocket
  - brain:    enunciato STT -> Hermes (streaming) -> Handy TTS WebSocket
  - uplink:   Handy TTS WebSocket -> (resample) -> audio out

Le sottoclassi possono aggiungere thread extra tramite `_extra_threads()`
(es. il watcher di stato della chiamata).

## Barge-in (Task #7)

Se l'interlocutore parla mentre il TTS sta riproducendo una risposta:
  - il downlink, durante il TTS, inoltra allo STT solo l'audio sopra una
    soglia di energia (filtra l'eco residua del TTS — euristica, non un AEC
    vero: vedi i limiti noti);
  - se ne risulta un nuovo enunciato, il brain interrompe la risposta in
    corso (svuota la coda audio del TTS e abortisce il segmento corrente) e
    processa subito il nuovo enunciato.
"""

from __future__ import annotations

import logging
import queue
import threading
import time

import numpy as np

from .audio_hfp import HfpAudioIO, resample
from .config import Config
from .stt_client import HandySttClient
from .tts_client import HandyTtsClient

log = logging.getLogger("callbridge.streaming")

# Handy /stt/stream lavora a 16 kHz: l'audio in ingresso viene ricampionato.
STT_RATE = 16000


def _rms(samples: np.ndarray) -> float:
    """Energia RMS di un blocco audio float32."""
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


class StreamingSession:
    """Loop di streaming bidirezionale audio <-> Handy <-> Hermes.

    `in_idx` / `out_idx` sono indici di device sounddevice (`None` = device
    di default del sistema operativo). `hermes` e' duck-typed:
    `respond(text) -> Iterator[str]`.
    """

    def __init__(
        self,
        config: Config,
        hermes,
        in_idx: int | None,
        out_idx: int | None,
        audio_rate: int,
        voice: str,
        lang: str,
        half_duplex: bool = False,
    ) -> None:
        self.cfg = config
        self.hermes = hermes
        self.in_idx = in_idx
        self.out_idx = out_idx
        self.audio_rate = audio_rate
        self.voice = voice
        self.lang = lang
        # half_duplex: mentre il TTS riproduce, NON inoltrare audio allo STT
        # (evita che il microfono catturi l'audio del TTS dalle casse). Usato
        # dal push-to-talk con le casse; le chiamate restano full-duplex.
        self.half_duplex = half_duplex
        self._stop = threading.Event()
        # _tts_active: il TTS sta riproducendo audio in questo momento.
        self._tts_active = threading.Event()
        # _processing: turno in elaborazione (half-duplex). Set dal momento in
        # cui l'enunciato viene inviato a Hermes fino a fine riproduzione audio.
        # Mentre e' attivo il microfono e' muto (non si ascolta).
        self._processing = threading.Event()
        # _barge_in: richiesta di abortire il segmento TTS in riproduzione.
        self._barge_in = threading.Event()
        # _listening: il microfono e' attivo e gli enunciati vengono accettati.
        # Falso durante reasoning + TTS + post-TTS warmup. Diverso da _processing
        # perche' resta False anche nella fase di "calibrazione" post-TTS dove
        # il mic ascolta ma il brain ignora i primi enunciati.
        self._listening = threading.Event()
        self._listening.set()  # inizialmente attivo
        self._threads: list[threading.Thread] = []

    def run(self) -> None:
        """Esegue la sessione fino a `stop()` (bloccante)."""
        stt = HandySttClient(self.cfg.handy_stt_url())
        tts = HandyTtsClient(self.cfg.handy_tts_url())
        try:
            stt.start()
            tts.start()
            tts.configure(voice=self.voice, lang=self.lang, speed=self.cfg.tts_speed)
        except (TimeoutError, OSError) as e:
            log.error("Apertura dei WebSocket di Handy fallita: %s", e)
            stt.close()
            tts.close()
            return

        with HfpAudioIO(self.in_idx, self.out_idx, self.audio_rate, self.cfg.block_ms) as audio:
            self._threads = [
                threading.Thread(target=self._downlink, args=(audio, stt),
                                 name="downlink", daemon=True),
                threading.Thread(target=self._brain, args=(stt, tts),
                                 name="brain", daemon=True),
                threading.Thread(target=self._uplink, args=(audio, tts),
                                 name="uplink", daemon=True),
            ]
            self._threads.extend(self._extra_threads())
            for t in self._threads:
                t.start()
            log.info("Sessione di streaming avviata (audio %d Hz)", self.audio_rate)

            # Attende la fine: _stop e' impostato da stop() o da un thread extra.
            self._stop.wait()
            log.info("Sessione di streaming in chiusura")

            # Ferma i thread PRIMA di chiudere gli stream audio.
            for t in self._threads:
                t.join(timeout=2.0)

        stt.close()
        tts.close()
        log.info("Sessione di streaming terminata")

    def stop(self) -> None:
        """Richiede la chiusura della sessione."""
        self._stop.set()

    def _extra_threads(self) -> list[threading.Thread]:
        """Thread aggiuntivi specifici della sottoclasse (default: nessuno)."""
        return []

    # --- thread di lavoro -------------------------------------------------

    def _downlink(self, audio: HfpAudioIO, stt: HandySttClient) -> None:
        """Audio in -> (resample 16 kHz) -> Handy STT.

        Durante il TTS inoltra solo l'audio sopra la soglia di energia, per
        non rimandare allo STT l'eco del TTS (euristica anti-eco — Task #7).
        
        Half-duplex: due fasi dopo il TTS:
          1) _processing set → mic completamente muto (niente audio allo STT)
          2) _processing clear, _listening clear → mic attivo per calibrazione
             rumore di fondo, ma il brain scarterà i primi enunciati (eco)
        """
        threshold = self.cfg.barge_in_energy_threshold
        gate = self.cfg.barge_in_enabled
        while not self._stop.is_set():
            try:
                chunk = audio.read()
            except Exception as e:  # noqa: BLE001 - stream chiuso o errore device
                log.warning("downlink: lettura fallita: %s", e)
                break
            if self.half_duplex:
                # Half-duplex: mentre _processing è attivo il mic è completamente muto.
                # Dopo che _processing si clears, il mic riprende ma _listening può
                # essere ancora False (fase warmup: l'audio va allo STT per calibrazione
                # ma il brain ignora gli enunciati).
                if self._processing.is_set():
                    continue
            elif gate and self._tts_active.is_set() and _rms(chunk) < threshold:
                # Full-duplex: filtra solo l'eco sotto soglia (barge-in attivo).
                continue
            if self.audio_rate != STT_RATE:
                chunk = resample(chunk, self.audio_rate, STT_RATE)
            stt.send_audio(chunk)

    def _brain(self, stt: HandySttClient, tts: HandyTtsClient) -> None:
        """Enunciato STT -> Hermes (streaming) -> Handy TTS, con barge-in."""
        while not self._stop.is_set():
            try:
                utterance = stt.utterances.get(timeout=0.5)
            except queue.Empty:
                continue

            # In half-duplex: se non siamo in fase di ascolto attivo, scarta.
            # Questo previene che eco del TTS o rumore durante il warmup venga
            # processato come enunciato valido.
            if self.half_duplex and not self._listening.is_set():
                log.debug("Brain: enunciato scartato (non in ascolto)")
                continue

            # In half-duplex (turn-based) lo STT spezza una frase lunga su pause
            # brevi in piu' enunciati: li uniamo in un solo turno aspettando una
            # pausa di silenzio credibile, cosi' si fa UNA sola richiesta a Hermes.
            if self.half_duplex:
                while True:
                    try:
                        more = stt.utterances.get(timeout=self.cfg.ptt_turn_pause_s)
                        utterance = f"{utterance} {more}".strip()
                    except queue.Empty:
                        break
                # Turno chiuso: da ora si SMETTE di ascoltare (mic muto) fino a
                # fine riproduzione della risposta + warmup post-TTS.
                self._processing.set()
                self._listening.clear()

            log.info("Interlocutore: %s", utterance)

            # Se il TTS sta ancora suonando una risposta precedente, questo
            # enunciato e' un barge-in: interrompi la risposta in corso.
            if self._tts_active.is_set():
                log.info("Barge-in: interrompo la risposta in corso")
                self._interrupt_tts(tts)

            try:
                interrupted = False
                # Hermes emette il testo a pezzi: lo si inoltra subito al TTS.
                for text_chunk in self.hermes.respond(utterance):
                    if self._stop.is_set():
                        interrupted = True
                        break
                    # Full-duplex (cuffie): un nuovo enunciato in coda significa
                    # che l'interlocutore sta gia' riparlando -> barge-in,
                    # abbandona la risposta. In half-duplex NON si abbandona
                    # (i turni sono gia' coalizzati sopra).
                    if not self.half_duplex and not stt.utterances.empty():
                        log.info("Barge-in durante la generazione: abbandono la risposta")
                        interrupted = True
                        break
                    # Metadati speciali: voice_change per cambio lingua/voce TTS a runtime
                    if isinstance(text_chunk, dict):
                        vc = text_chunk.get("voice_change")
                        if vc and isinstance(vc, dict):
                            new_voice = vc.get("voice", self.voice)
                            new_lang = vc.get("lang", self.lang)
                            log.info("🔊 Cambio voce TTS: %s/%s → %s/%s",
                                     self.voice, self.lang, new_voice, new_lang)
                            self.voice = new_voice
                            self.lang = new_lang
                            tts.configure(voice=new_voice, lang=new_lang)
                        continue
                    tts.send_text(text_chunk)
                if not interrupted:
                    tts.flush()
                # Half-duplex: attendi che TUTTO l'audio della risposta sia stato
                # riprodotto prima di riprendere l'ascolto.
                if self.half_duplex and not interrupted:
                    self._wait_tts_finished(tts)
            except Exception as e:  # noqa: BLE001 - errore lato Hermes
                log.error("Hermes ha fallito sull'enunciato: %s", e)
            finally:
                if self.half_duplex:
                    # === FASE 1: Attendi che il TTS finisca realmente ===
                    # _wait_tts_finished ritorna quando la coda e' vuota da 0.6s,
                    # ma il buffer audio del device potrebbe ancora star suonando.
                    # _processing resta set → mic completamente muto.
                    
                    # === FASE 2: Pausa post-TTS ===
                    # Aspetta che l'eco del TTS si spenga fisicamente dalle casse.
                    # Il mic resta muto durante questa fase.
                    post_tts_pause = self.cfg.ptt_post_tts_pause_s
                    if post_tts_pause > 0:
                        log.debug("Post-TTS mute window: %.1fs", post_tts_pause)
                        time.sleep(post_tts_pause)
                    
                    # Scarta enunciati accumulati (non dovrebbe essercene nessuno
                    # perche' il mic era muto, ma per sicurezza).
                    try:
                        while True:
                            stt.utterances.get_nowait()
                    except queue.Empty:
                        pass
                    
                    # === FASE 3: Warmup di ascolto ===
                    # Sblocca il mic (audio va allo STT per calibrazione rumore)
                    # ma il brain continua a scartare enunciati per un periodo.
                    # Questo dà tempo allo STT di calibrarsi sul rumore di fondo
                    # reale e all'eco residua di spegnersi completamente.
                    self._processing.clear()
                    warmup = self.cfg.ptt_listen_warmup_s
                    if warmup > 0:
                        log.debug("Listen warmup: %.1fs (mic ON, brain ignores)", warmup)
                        time.sleep(warmup)
                        # Scarta tutti gli enunciati generati durante il warmup
                        try:
                            while True:
                                stt.utterances.get_nowait()
                        except queue.Empty:
                            pass
                    
                    # === FASE 4: Ascolto attivo ===
                    # Ora il brain accetta enunciati dallo STT.
                    self._listening.set()
                    log.debug("Ascolto attivo")

    def _wait_tts_finished(self, tts: HandyTtsClient,
                           start_timeout: float = 12.0, quiet: float = 1.0) -> None:
        """Attende l'avvio e poi il completamento della riproduzione TTS.

        Aspetta fino a `start_timeout` che arrivi il primo audio (Hermes puo'
        metterci a generare); se non arriva nulla, la risposta era vuota -> esce.
        Poi attende che coda audio vuota e nessun segmento in riproduzione per
        `quiet` secondi = riproduzione completata.
        """
        t0 = time.monotonic()
        while time.monotonic() - t0 < start_timeout:
            if self._stop.is_set():
                return
            if self._tts_active.is_set() or not tts.audio.empty():
                break
            time.sleep(0.05)
        else:
            return  # nessun audio prodotto (risposta vuota)
        last_active = time.monotonic()
        while not self._stop.is_set():
            if self._tts_active.is_set() or not tts.audio.empty():
                last_active = time.monotonic()
            elif time.monotonic() - last_active >= quiet:
                return
            time.sleep(0.05)

    def _uplink(self, audio: HfpAudioIO, tts: HandyTtsClient) -> None:
        """Handy TTS -> (resample -> rate audio) -> audio out."""
        while not self._stop.is_set():
            try:
                seg = tts.audio.get(timeout=0.5)
            except queue.Empty:
                self._tts_active.clear()
                continue

            self._tts_active.set()
            self._barge_in.clear()
            pcm = seg.samples
            if seg.sample_rate != self.audio_rate:
                pcm = resample(pcm, seg.sample_rate, self.audio_rate)
            # Scrive a blocchi controllando stop e barge-in: chiusura reattiva
            # e interruzione immediata della risposta.
            block = audio.block_frames
            for i in range(0, len(pcm), block):
                if self._stop.is_set() or self._barge_in.is_set():
                    break
                try:
                    audio.write(pcm[i:i + block])
                except Exception as e:  # noqa: BLE001 - stream chiuso o errore device
                    log.warning("uplink: scrittura fallita: %s", e)
                    return

    def _interrupt_tts(self, tts: HandyTtsClient) -> None:
        """Aborta la riproduzione TTS in corso e svuota la coda dei segmenti."""
        self._barge_in.set()
        drained = 0
        try:
            while True:
                tts.audio.get_nowait()
                drained += 1
        except queue.Empty:
            pass
        if drained:
            log.debug("Barge-in: scartati %d segmenti audio in coda", drained)
