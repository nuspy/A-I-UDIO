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


def create_app(
    config: Config,
    bridge: CallBridge | None = None,
    ptt: PushToTalkManager | None = None,
    copilot=None,
) -> Flask:
    """Costruisce l'app Flask del server di controllo.

    `bridge` puo' essere passato dall'esterno (es. per condividere Hermes
    vero); se assente ne viene creato uno con lo StubHermes.

    `ptt` e `copilot` sono il PushToTalkManager e il CopilotController
    dell'istanza unica (`main.py all`): servono agli endpoint /session/* e
    /copilot/* (GUI). Se assenti quegli endpoint rispondono 503.
    """
    app = Flask(__name__)
    bridge = bridge or CallBridge(config, StubHermes())
    # Riferimenti condivisi per i blueprint (sessioni, copilota, avatar, diag).
    app.config["CB_CONFIG"] = config
    app.config["CB_BRIDGE"] = bridge
    app.config["CB_PTT"] = ptt
    app.config["CB_COPILOT"] = copilot

    # Blueprint della GUI (Control Center): sessioni voce, persone/avatar,
    # configurazione, stato/controllo componenti, diagnostica per i test guidati.
    from .api_components import bp as components_bp
    from .api_config import bp as config_bp
    from .api_diag import bp as diag_bp
    from .api_personas import bp as personas_bp
    from .api_session import bp as session_bp
    for blueprint in (session_bp, personas_bp, config_bp, components_bp, diag_bp):
        app.register_blueprint(blueprint)

    # --- Router trasporti: sceglie da solo GSM (preferito) vs Android (fallback)
    _gsm_brain_cache: dict = {}

    def _gsm_brain():
        if "b" not in _gsm_brain_cache:
            from .brains import make_full_brain
            _gsm_brain_cache["b"] = make_full_brain(config, label="gsm")
        return _gsm_brain_cache["b"]

    router = None
    if (config.call_transport or "auto").lower() != "off":
        from .transport import CallRouter
        router = CallRouter(config, bridge, _gsm_brain)
        try:
            router.setup()
        except Exception as e:  # noqa: BLE001 - il rilevamento non deve impedire l'avvio
            log.error("Router trasporti: setup fallito: %s", e)

    def _authorized() -> bool:
        if not config.control_auth_token:
            return True
        return request.headers.get("Authorization") == f"Bearer {config.control_auth_token}"

    @app.before_request
    def _auth_gate():
        # Preflight CORS: il browser non allega l'Authorization alle OPTIONS.
        if request.method == "OPTIONS":
            return ("", 204)
        if request.path == "/health":
            return None
        if not _authorized():
            return jsonify({"error": "unauthorized"}), 401
        return None

    @app.after_request
    def _cors(resp):
        # Il Control Center (webview Tauri) chiama queste API con fetch.
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        return resp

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
        """Chiamata in uscita sul trasporto auto-selezionato (GSM o Android).

        Campi opzionali: voice, lang, greeting, e `transport` per forzare
        ("gsm"/"android") scavalcando la selezione automatica.
        """
        body = request.get_json(silent=True) or {}
        number = (body.get("number") or "").strip()
        if not number:
            return jsonify({"error": "campo 'number' mancante"}), 400

        voice = body.get("voice")
        lang = body.get("lang")
        if router is not None:
            return jsonify(router.place_call(
                number, voice=voice, lang=lang,
                greeting=body.get("greeting"), force=body.get("transport")))

        # legacy (call_transport=off): solo Android
        bridge.start_outgoing_call(number, voice=voice, lang=lang,
                                   stt_model=body.get("stt_model"))
        return jsonify({
            "status": "calling",
            "number": number,
            "voice": voice or config.default_voice,
            "lang": lang or config.default_lang,
        })

    @app.post("/hangup")
    def hangup():
        if router is not None:
            return jsonify(router.hangup())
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

    @app.get("/transport")
    def transport():
        """Stato del rilevamento + trasporto selezionato. `?refresh=1` ri-rileva."""
        if router is None:
            return jsonify({"selected": None, "mode": "off"})
        if request.args.get("refresh"):
            router.refresh()
        return jsonify(router.status())

    return app


def run_server(
    config: Config,
    bridge: CallBridge | None = None,
    start_ptt: bool = True,
    ptt: PushToTalkManager | None = None,
    copilot=None,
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
    #
    # Il PTT usa due "cervelli":
    #   brain_full    (F1/F2) = agente completo via ACP (con tools/skills) se
    #                 acp_enabled=true, altrimenti HermesClient/stub.
    #   brain_limited (F3)    = HermesClient (phone server, senza tools).
    if not start_ptt:
        log.info("Push-to-talk gestito esternamente (start_ptt=False)")
    elif config.push_to_talk_enabled:
        from .brains import make_full_brain, make_limited_brain
        brain_full = make_full_brain(config, label="ptt")
        brain_limited = make_limited_brain(config)
        # Avvia warm-up ACP in background (non blocca il server)
        if hasattr(brain_full, "warm_up"):
            import threading
            threading.Thread(target=brain_full.warm_up, name="acp-warmup", daemon=True).start()
        manager = PushToTalkManager(config, brain_full, brain_limited)
        manager.start()
        ptt = ptt or manager  # esponi anche /session/* in modalita' standalone
    else:
        log.info("Push-to-talk disabilitato (push_to_talk_enabled=false)")

    app = create_app(config, bridge, ptt=ptt, copilot=copilot)
    log.info(
        "Control server in ascolto su http://%s:%d",
        config.control_host,
        config.control_port,
    )
    app.run(host=config.control_host, port=config.control_port, threaded=True)
