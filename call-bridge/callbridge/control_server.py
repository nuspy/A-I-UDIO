"""Server HTTP di controllo dell'orchestrator.

L'orchestrator e' **server** per:
  - i comandi che partono da Hermes (e dalla skill per agenti)
  - le chiamate in uscita

Hermes e la skill sono **client** di questa API. Le chiamate in *arrivo*
seguono il verso opposto (l'orchestrator notifica Hermes — vedi Task #11).

Endpoint:
  GET  /health             - liveness (senza auth)
  GET  /status             - stato orchestrator + telefono + modelli Handy
  POST /prepare            - carica i modelli in vista di una chiamata
  POST /call               - chiamata in uscita {number, voice?, lang?, stt_model?}
  POST /hangup             - termina la chiamata corrente
  GET  /models/available   - voci/lingue disponibili            (proxy -> Handy)
  POST /models/load        - carica modelli in VRAM             (proxy -> Handy)
  POST /models/unload      - scarica modelli dalla VRAM         (proxy -> Handy)
  GET  /models/status      - stato dei modelli in VRAM          (proxy -> Handy)

Auth: header `Authorization: Bearer <control_auth_token>` (tranne /health).
"""

from __future__ import annotations

import logging

from flask import Flask, jsonify, request

from .config import Config
from .handy_client import HandyError
from .hermes_client import HermesClient
from .orchestrator import CallBridge
from .ptt import PushToTalkManager
from .stubs import StubHermes

log = logging.getLogger("callbridge.control")


def create_app(config: Config, bridge: CallBridge | None = None) -> Flask:
    """Costruisce l'app Flask del server di controllo.

    `bridge` puo' essere passato dall'esterno (es. per condividere Hermes
    vero); se assente ne viene creato uno con lo StubHermes.
    """
    app = Flask(__name__)
    bridge = bridge or CallBridge(config, StubHermes())

    def _authorized() -> bool:
        if not config.control_auth_token:
            return True
        return request.headers.get("Authorization") == f"Bearer {config.control_auth_token}"

    @app.before_request
    def _auth_gate():
        if request.path == "/health":
            return None
        if not _authorized():
            return jsonify({"error": "unauthorized"}), 401
        return None

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/status")
    def status():
        return jsonify(bridge.status())

    @app.post("/prepare")
    def prepare():
        """Hermes avvisa che sta per chiamare: carica i modelli e rispondi."""
        body = request.get_json(silent=True) or {}
        try:
            result = bridge.prepare(
                stt_model=body.get("stt_model", config.default_stt_model),
                tts=body.get("tts", True),
            )
        except HandyError as e:
            return jsonify({"status": "error", "message": str(e)}), 502
        return jsonify(result)

    @app.post("/call")
    def call():
        """Chiamata in uscita: avvia il driver (prepare + dial + sessione audio)."""
        body = request.get_json(silent=True) or {}
        number = (body.get("number") or "").strip()
        if not number:
            return jsonify({"error": "campo 'number' mancante"}), 400

        voice = body.get("voice")
        lang = body.get("lang")
        stt_model = body.get("stt_model")

        # Non bloccante: il driver gestisce prepare, dial e sessione di streaming.
        bridge.start_outgoing_call(number, voice=voice, lang=lang, stt_model=stt_model)
        return jsonify({
            "status": "calling",
            "number": number,
            "voice": voice or config.default_voice,
            "lang": lang or config.default_lang,
        })

    @app.post("/hangup")
    def hangup():
        result = bridge.hangup()
        code = 200 if result.get("status") == "ok" else 502
        return jsonify(result), code

    # --- proxy verso il canale di controllo di Handy --------------------

    @app.get("/models/available")
    def models_available():
        try:
            return jsonify(bridge.handy.models_available())
        except HandyError as e:
            return jsonify({"error": str(e)}), 502

    @app.post("/models/load")
    def models_load():
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(
                bridge.handy.load_models(
                    stt_model=body.get("stt_model"), tts=body.get("tts", True)
                )
            )
        except HandyError as e:
            return jsonify({"error": str(e)}), 502

    @app.post("/models/unload")
    def models_unload():
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(bridge.handy.unload_models(body.get("component", "all")))
        except HandyError as e:
            return jsonify({"error": str(e)}), 502

    @app.get("/models/status")
    def models_status():
        try:
            return jsonify(bridge.handy.models_status())
        except HandyError as e:
            return jsonify({"error": str(e)}), 502

    # --- Modem GSM/GPRS USB (SIM800C) — attivo SOLO se gsm_enabled --------
    # Chiamate cellulari dirette dal PC via AT su porta seriale (alternativa al
    # giro Bluetooth-HFP). Audio turn-based a file (vedi gsm_call.py). Off di
    # default: non apre la seriale ne' aggiunge endpoint se gsm_enabled=False.
    if config.gsm_enabled:
        import threading

        from .gsm_call import GsmCallSession
        from .gsm_modem import GsmModem

        _gsm: dict = {"modem": None, "session": None}

        def _gsm_brain():
            if config.acp_enabled:
                from .acp_client import AcpAgentClient
                return AcpAgentClient(config)
            return StubHermes()

        def _gsm_mark_ended() -> None:
            if _gsm["session"] is not None:
                _gsm["session"].mark_ended()

        def _gsm_on_incoming(number: str | None) -> None:
            log.info("GSM: chiamata in arrivo da %s", number or "sconosciuto")
            if not config.gsm_auto_answer or _gsm["modem"] is None:
                return

            def _run() -> None:
                sess = GsmCallSession(config, _gsm["modem"], _gsm_brain())
                _gsm["session"] = sess
                sess.run_answer()

            threading.Thread(target=_run, name="gsm-answer", daemon=True).start()

        try:
            _gsm["modem"] = GsmModem(
                config.gsm_port, config.gsm_baud,
                on_incoming_call=_gsm_on_incoming,
                on_call_ended=_gsm_mark_ended,
            )
            _gsm["modem"].open()
            log.info("Modem GSM abilitato su %s (endpoint /gsm/*)", config.gsm_port)
        except Exception as e:  # noqa: BLE001 - seriale assente/occupata
            log.error("Modem GSM non apribile su %s: %s", config.gsm_port, e)
            _gsm["modem"] = None

        @app.get("/gsm/status")
        def gsm_status():
            if _gsm["modem"] is None:
                return jsonify({"error": "modem non disponibile"}), 503
            return jsonify(_gsm["modem"].status())

        @app.post("/gsm/call")
        def gsm_call():
            if _gsm["modem"] is None:
                return jsonify({"error": "modem non disponibile"}), 503
            body = request.get_json(silent=True) or {}
            number = (body.get("number") or "").strip()
            if not number:
                return jsonify({"error": "campo 'number' mancante"}), 400

            def _run() -> None:
                sess = GsmCallSession(config, _gsm["modem"], _gsm_brain())
                _gsm["session"] = sess
                sess.run_outgoing(number, greeting=body.get("greeting") or "Pronto?")

            threading.Thread(target=_run, name="gsm-call", daemon=True).start()
            return jsonify({"status": "calling", "number": number, "transport": "gsm"})

        @app.post("/gsm/hangup")
        def gsm_hangup():
            if _gsm["modem"] is not None:
                _gsm_mark_ended()
                _gsm["modem"].hangup()
            return jsonify({"status": "ok"})

    return app


def run_server(
    config: Config,
    bridge: CallBridge | None = None,
    start_ptt: bool = True,
) -> None:
    """Avvia il server di controllo, il watcher delle chiamate in arrivo e il
    push-to-talk (bloccante).

    Se `bridge` non e' passato, ne viene creato uno con il client Hermes scelto
    in base a `config.hermes_mode`:
      - `"http"`  -> `HermesClient` verso `hermes_base_url` (vedi skill/SKILL.md)
      - altro     -> `StubHermes` (eco locale, utile per i test)

    `start_ptt=False` quando il push-to-talk "ricco" (overlay, F1/F2/F3, ACP)
    e' gestito altrove nello stesso processo (vedi `main.py all`): evita la
    doppia registrazione delle hotkey.
    """
    if bridge is None:
        if config.hermes_mode == "http":
            log.info("Hermes integration: HTTP (%s)", config.hermes_base_url)
            hermes = HermesClient(config)
        else:
            log.info("Hermes integration: stub (eco locale)")
            hermes = StubHermes()
        bridge = CallBridge(config, hermes)
    # Mentre il server e' attivo, l'orchestrator vigila anche sulle chiamate
    # in arrivo (le accetta e le gestisce in autonomia — Task #11)
    bridge.start_incoming_watcher()
    # ...e (se abilitato e non gestito altrove) sulla hotkey push-to-talk per il
    # dialogo diretto utente <-> Hermes. Disabilitato quando la combinazione e'
    # gia' registrata da un altro programma (es. Handy possiede Ctrl+Space).
    if not start_ptt:
        log.info("Push-to-talk gestito esternamente (start_ptt=False)")
    elif config.push_to_talk_enabled:
        PushToTalkManager(config, bridge.hermes).start()
    else:
        log.info("Push-to-talk disabilitato (push_to_talk_enabled=false)")

    app = create_app(config, bridge)
    log.info(
        "Control server in ascolto su http://%s:%d",
        config.control_host,
        config.control_port,
    )
    app.run(host=config.control_host, port=config.control_port, threaded=True)
