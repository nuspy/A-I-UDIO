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
import re
import threading
import time

import numpy as np

from .audio_hfp import HfpAudioIO, resample
from .config import Config
from .stt_client import STT_RATE, HandySttClient
from .text_sanitize import TtsTextFilter
from .tts_client import HandyTtsClient
from .util import coalesce_utterances, drain_queue

log = logging.getLogger("callbridge.streaming")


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
        # Testo dell'ultima risposta pronunciata: serve alla guardia anti-eco
        # (se un enunciato coincide con quanto appena detto = TTS rientrato dal
        # microfono, non e' l'utente).
        self._last_response = ""
        # _cooldown: subito DOPO il TTS il mic resta muto un attimo (coda audio),
        # ma NON e' piu' "elaborazione": l'overlay deve mostrare "ascolto".
        self._cooldown = threading.Event()
        self._threads: list[threading.Thread] = []

    @staticmethod
    def _words(s: str) -> list[str]:
        return re.findall(r"\w+", s.lower())

    def _looks_like_echo(self, utterance: str) -> bool:
        """True se l'enunciato e' l'eco del TTS appena riprodotto.

        Criterio PRUDENTE (per non scartare frasi vere dell'utente che per caso
        condividono vocabolario): l'enunciato e' eco se e' contenuto quasi
        verbatim nell'ultima risposta (sottostringa di parole), oppure se e'
        lungo e ricalca quasi tutte le parole nell'ordine.
        """
        uw = self._words(utterance)
        if len(uw) < 3 or not self._last_response:
            return False
        u = " ".join(uw)
        r = " ".join(self._words(self._last_response))
        if u in r:                      # eco verbatim (anche parziale)
            return True
        last = set(self._words(self._last_response))
        overlap = sum(1 for w in uw if w in last) / len(uw)
        return overlap >= 0.85 and len(uw) >= 6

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
                # Half-duplex: mic muto mentre si elabora (_processing) e nella
                # breve coda post-TTS (_cooldown), per non ricatturare l'audio.
                if self._processing.is_set() or self._cooldown.is_set():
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
                utterance = coalesce_utterances(
                    stt.utterances, utterance, self.cfg.ptt_turn_pause_s,
                    stop=self._stop)
                # Guardia anti-eco: se l'enunciato coincide in gran parte con
                # quanto APPENA detto, e' il TTS rientrato dal microfono -> non
                # e' l'utente: scartalo e RESTA in ascolto (niente turno nuovo).
                if self._looks_like_echo(utterance):
                    log.info("Scartato come eco del TTS: %r", utterance)
                    continue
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
                text_filter = TtsTextFilter()
                spoken_parts: list[str] = []
                raw_parts: list[str] = []
                # La risposta viene ACCUMULATA per intero (ripulita per frasi
                # dal filtro) e inviata al TTS in UN colpo solo a fine
                # generazione: un solo flusso audio continuo. Inviarla frase
                # per frase durante la generazione lasciava pause (il tempo di
                # generazione della frase successiva) che facevano scattare il
                # fine-riproduzione e riaprivano il microfono a meta' risposta
                # -> risposta "spezzata" e turni misti.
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
                    raw_parts.append(text_chunk)
                    spoken_parts.extend(text_filter.feed(text_chunk))
                full = ""
                if not interrupted:
                    spoken_parts.extend(text_filter.flush())
                    full = " ".join(p.strip() for p in spoken_parts if p.strip())
                    if full:
                        log.info("TTS <- %r", full)
                        tts.send_text(full)
                        tts.flush()
                        self._last_response = full
                if not spoken_parts:
                    # Nessun parlato: l'agente ha prodotto solo una chiamata-tool
                    # (in TESTO, non eseguita dall'ACP) oppure proprio nulla.
                    raw = "".join(raw_parts)
                    if raw.strip():
                        log.warning("Solo tool-call in testo (ACP non l'ha eseguita "
                                    "-> nessuna risposta): %r", raw[:400])
                    else:
                        log.warning("Agente: risposta VUOTA (nessun testo).")
                # Half-duplex: attendi che TUTTO l'audio della risposta sia stato
                # riprodotto prima di riprendere l'ascolto. Solo se c'e' davvero
                # audio in arrivo (altrimenti niente attesa a vuoto di 12s).
                if self.half_duplex and full:
                    self._wait_tts_finished(tts)
            except Exception as e:  # noqa: BLE001 - errore lato Hermes
                log.error("Hermes ha fallito sull'enunciato: %s", e)
            finally:
                if self.half_duplex:
                    # Risposta finita: NON e' piu' "elaborazione". Si entra in una
                    # breve fase di COOLDOWN: il mic resta muto (coda audio del TTS
                    # + eco fisica dalle casse), ma l'overlay mostra "ascolto", non
                    # "elaborazione" (era questo il falso "torna a elaborare" di 1-2s).
                    self._processing.clear()
                    self._cooldown.set()
                    cooldown = self.cfg.ptt_post_tts_pause_s + self.cfg.ptt_listen_warmup_s
                    if cooldown > 0:
                        log.debug("Cooldown post-TTS (mic muto, overlay=ascolto): %.1fs",
                                  cooldown)
                        time.sleep(cooldown)
                    # Scarta tutto cio' che fosse colato nello STT (eco/coda).
                    drain_queue(stt.utterances)
                    # Ascolto attivo.
                    self._cooldown.clear()
                    self._listening.set()
                    log.debug("Ascolto attivo")

    def _wait_tts_finished(self, tts: HandyTtsClient,
                           start_timeout: float = 12.0, quiet: float = 1.5) -> None:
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
        drained = drain_queue(tts.audio)
        if drained:
            log.debug("Barge-in: scartati %d segmenti audio in coda", drained)
