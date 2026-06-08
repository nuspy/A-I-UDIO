"""Push-to-talk: dialogo diretto utente <-> Hermes via hotkey.

L'utente preme una combinazione di tasti (default `Ctrl+Space`) per
aprire/chiudere una sessione di conversazione che usa i device audio di
**default del sistema operativo** (mic e casse del PC) — distinti
dall'endpoint Bluetooth HFP usato per le telefonate.

Premi la hotkey: parte la sessione (mic -> STT -> Hermes -> TTS -> casse).
Premila di nuovo: la sessione si chiude.
"""

from __future__ import annotations

import logging
import threading
import uuid

import requests
from pynput import keyboard

from .audio_hfp import negotiate_sample_rate
from .config import Config
from .hermes_client import HermesClient, HermesSession
from .streaming import StreamingSession

log = logging.getLogger("callbridge.ptt")


class PushToTalkSession(StreamingSession):
    """Sessione push-to-talk: `StreamingSession` sui device di default dell'OS,
    senza watcher di stato (non c'e' una telefonata da sorvegliare)."""


class PushToTalkManager:
    """Ascolta la hotkey globale e apre/chiude la sessione push-to-talk."""

    def __init__(self, config: Config, brain_full, brain_limited=None, overlay=None,
                 copilot=None) -> None:
        self.cfg = config
        # brain_full: agente Hermes COMPLETO (ACP, con tool) -> F1/F2.
        # brain_limited: modello LIMITATO (phone server) -> F3 (simulazione).
        self.brain_full = brain_full
        self.brain_limited = brain_limited if brain_limited is not None else brain_full
        self.overlay = overlay  # BrainOverlay (o None se UI non disponibile)
        self.copilot = copilot  # CopilotController (o None) -> Shift+F4
        self._session: PushToTalkSession | None = None
        # Callback di chiusura della sessione Hermes (None per lo stub).
        self._session_end = None
        self._lock = threading.Lock()
        self._listener: keyboard.GlobalHotKeys | None = None

    def start(self) -> None:
        """Registra le hotkey globali (non bloccante).

        Tutte le hotkey sono TURN-BASED: durante reasoning + riproduzione il
        microfono e' MUTO (niente ascolto -> niente interruzioni del task).
        - F1 / F2: agente COMPLETO.
        - F3: modello LIMITATO (simulazione telefonate).
        """
        hk_f1 = self._to_pynput(self.cfg.push_to_talk_hotkey)
        hk_f2 = self._to_pynput(self.cfg.push_to_talk_hotkey_fullduplex)
        hk_f3 = self._to_pynput(self.cfg.push_to_talk_hotkey_limited)
        hotkeys = {
            hk_f1: lambda: self._toggle(self.brain_full, half_duplex=True),
            hk_f2: lambda: self._toggle(self.brain_full, half_duplex=True),
            hk_f3: lambda: self._toggle(self.brain_limited, half_duplex=True),
        }
        # Shift+F4: copilota da conversazione (apre/chiude la finestra).
        if self.copilot is not None:
            hotkeys[self._to_pynput(self.cfg.push_to_talk_hotkey_copilot)] = self._toggle_copilot
        try:
            self._listener = keyboard.GlobalHotKeys(hotkeys)
            self._listener.start()
        except Exception as e:  # noqa: BLE001 - hotkey non valida o backend assente
            log.error("Push-to-talk non avviato: %s", e)
            return
        log.info("Push-to-talk attivo (turn-based, mic muto durante reasoning/TTS): "
                 "%s/%s (agente completo), %s (limitato/simulazione)%s",
                 self.cfg.push_to_talk_hotkey, self.cfg.push_to_talk_hotkey_fullduplex,
                 self.cfg.push_to_talk_hotkey_limited,
                 f", {self.cfg.push_to_talk_hotkey_copilot} (copilota)" if self.copilot else "")

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        self._stop_session()
        if self.copilot is not None:
            try:
                self.copilot._deactivate()
            except Exception as e:  # noqa: BLE001
                log.warning("Copilota: stop fallito: %s", e)

    def _toggle_copilot(self) -> None:
        if self.copilot is not None:
            self.copilot.toggle()

    # --- gestione sessione -----------------------------------------------

    def _toggle(self, brain, half_duplex: bool) -> None:
        with self._lock:
            if self._session is None:
                self._start_session_locked(brain, half_duplex)
            else:
                self._stop_session_locked()

    def _start_session_locked(self, brain, half_duplex: bool) -> None:
        in_idx = self.cfg.ptt_input_device   # None = device di default dell'OS
        out_idx = self.cfg.ptt_output_device
        # Assicura che i modelli TTS (e STT) siano caricati in Handy: la
        # `StreamingSession` apre subito il WebSocket /tts/stream, che fallisce
        # con TimeoutError se Kokoro/Piper non e' in VRAM -> la sessione
        # abortirebbe senza fare nulla.
        try:
            resp = requests.post(
                self.cfg.handy_base_url() + "/models/load",
                json={"tts": True}, timeout=180,
            )
            log.info("Push-to-talk: modelli caricati (%s)", resp.json())
        except Exception as e:  # noqa: BLE001 - Handy non raggiungibile
            log.error("Push-to-talk: caricamento modelli fallito: %s", e)
            return
        try:
            rate = negotiate_sample_rate(in_idx, out_idx, self.cfg.sample_rate)
        except Exception as e:  # noqa: BLE001 - device di default non disponibili
            log.error("Push-to-talk: device audio non disponibili: %s", e)
            return
        # `StreamingSession._brain` chiama `hermes.respond(text)` (1 argomento).
        # Lo stub espone gia' quella firma; il `HermesClient` reale invece ha
        # `respond(session_id, text, direction)` e va avvolto in una
        # `HermesSession` (come fa l'orchestrator per le chiamate). Notifichiamo
        # Hermes con una "outgoing-call" sintetica cosi' conosce lingua/voce.
        # `StreamingSession._brain` chiama `brain.respond(text)` (1 argomento).
        # L'AcpAgentClient e lo Stub espongono gia' quella firma; il
        # `HermesClient` (phone server limitato) ha invece
        # `respond(session_id, text, direction)` e va avvolto in `HermesSession`.
        hermes_obj = brain
        self._session_end = None
        if isinstance(brain, HermesClient):
            session_id = f"ptt-{uuid.uuid4().hex[:12]}"
            brain.notify_outgoing(
                session_id, "(push-to-talk)",
                self.cfg.default_voice, self.cfg.default_lang,
            )
            hsession = HermesSession(brain, session_id, "OUTGOING")
            hermes_obj = hsession
            self._session_end = hsession.end
        session = PushToTalkSession(
            self.cfg, hermes_obj, in_idx, out_idx, rate,
            self.cfg.default_voice, self.cfg.default_lang,
            half_duplex=half_duplex,
        )
        self._session = session
        # Overlay a 3 stati: ascolto (blu) -> reasoning (ambra, a registrazione
        # finita mentre Hermes elabora) -> parla (viola, mentre il TTS riproduce).
        if self.overlay is not None:
            self.overlay.set_state_fn(
                lambda s=session: "speaking" if s._tts_active.is_set()
                else ("reasoning" if s._processing.is_set() else "listening")
            )
        threading.Thread(
            target=self._run_session, args=(session,),
            name="ptt-session", daemon=True,
        ).start()
        log.info("Push-to-talk: sessione avviata (%s)",
                 "half-duplex" if half_duplex else "full-duplex")

    def _run_session(self, session: PushToTalkSession) -> None:
        try:
            session.run()
        finally:
            with self._lock:
                if self._session is session:
                    self._session = None
                    if self.overlay is not None:
                        self.overlay.set_state_fn(lambda: "hidden")

    def _stop_session(self) -> None:
        with self._lock:
            self._stop_session_locked()

    def _stop_session_locked(self) -> None:
        if self._session is not None:
            log.info("Push-to-talk: sessione chiusa")
            self._session.stop()
            self._session = None
            if self.overlay is not None:
                self.overlay.set_state_fn(lambda: "hidden")
            if self._session_end is not None:
                try:
                    self._session_end()
                except Exception as e:  # noqa: BLE001 - Hermes non raggiungibile
                    log.warning("Push-to-talk: notifica call-ended fallita: %s", e)
                self._session_end = None

    @staticmethod
    def _to_pynput(hotkey: str) -> str:
        """Converte "shift+f1" nel formato di pynput "<shift>+<f1>"."""
        special = {
            "ctrl", "alt", "shift", "cmd", "space", "tab", "esc",
            "enter", "up", "down", "left", "right",
        }
        # tasti funzione f1..f24 (pynput li vuole come <f1>, <f2>, ...)
        special |= {f"f{i}" for i in range(1, 25)}
        parts = []
        for raw in hotkey.lower().split("+"):
            key = raw.strip()
            parts.append(f"<{key}>" if key in special else key)
        return "+".join(parts)
