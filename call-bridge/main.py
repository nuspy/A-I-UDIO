"""Entrypoint del call-bridge — agente telefonico AI (host Windows).

Comandi:
  python main.py devices        elenca i device audio HFP rilevati
  python main.py ping           verifica la connessione con l'app Android
  python main.py call <numero>  chiama un numero e avvia la conversazione
  python main.py answer         attende una chiamata in arrivo e risponde
  python main.py serve          avvia il server di controllo (API per Hermes/skill)
  python main.py ptt            push-to-talk (hotkey) + voice gateway per l'app Android
  python main.py gateway        avvia solo il voice gateway (WebSocket per l'app Android)
  python main.py all            ISTANZA UNICA: control server + gateway + push-to-talk

STT/TTS sono i client WebSocket reali verso Handy. Hermes e' reale
(`HermesClient`, HTTP/SSE verso `hermes_base_url`) se `config.hermes_mode ==
"http"`, altrimenti uno stub a eco locale (`callbridge/stubs.py`).
"""

from __future__ import annotations

import argparse
import logging
import sys

from callbridge.config import Config
from callbridge.orchestrator import CallBridge
from callbridge.phone_client import PhoneControlClient
from callbridge.stubs import StubHermes


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(name)-24s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )


def _cmd_devices() -> None:
    import sounddevice as sd

    from callbridge.audio_hfp import find_hfp_devices

    in_idx, out_idx = find_hfp_devices()
    print(f"downlink (input)  [{in_idx}] {sd.query_devices(in_idx)['name']}")
    print(f"uplink   (output) [{out_idx}] {sd.query_devices(out_idx)['name']}")


def _cmd_ping(cfg: Config) -> None:
    phone = PhoneControlClient(cfg)
    if phone.health():
        print(f"OK — telefono raggiungibile su {cfg.base_url()}")
        print("status:", phone.status())
    else:
        print(f"FALLITO — nessuna risposta da {cfg.base_url()}")
        print("Verifica IP/porta/token nel config e che l'app Android sia avviata.")
        sys.exit(1)


def _cmd_call(cfg: Config, number: str) -> None:
    bridge = CallBridge(cfg, StubHermes())
    driver = bridge.start_outgoing_call(number)
    try:
        driver.join()
    except KeyboardInterrupt:
        print("\nInterrotto dall'utente.")
        bridge.hangup()
        driver.join(timeout=3.0)


def _cmd_answer(cfg: Config) -> None:
    bridge = CallBridge(cfg, StubHermes())
    driver = bridge.start_incoming_answer()
    try:
        driver.join()
    except KeyboardInterrupt:
        print("\nInterrotto dall'utente.")
        bridge.hangup()
        driver.join(timeout=3.0)


def _cmd_serve(cfg: Config) -> None:
    from callbridge.control_server import run_server

    run_server(cfg)


def _build_brains(cfg: Config, log: logging.Logger):
    """Crea (brain_full, brain_limited, brain_copilot) per il push-to-talk.

    - COMPLETO (F1/F2): agente Hermes via ACP (tool/azioni) se abilitato,
      altrimenti il modello scelto da hermes_mode.
    - LIMITATO (F3, simulazione telefonate): phone server HTTP / stub.
    - COPILOTA (Shift+F4): istanza dedicata (l'ACP parte lazy alla 1a
      attivazione) per non mischiare il contesto col PTT.
    """
    from callbridge.brains import make_full_brain, make_limited_brain

    brain_full = make_full_brain(cfg, label="ptt")
    brain_limited = make_limited_brain(cfg)
    brain_copilot = None
    if cfg.copilot_enabled:
        brain_copilot = (make_full_brain(cfg, label="copilota")
                         if cfg.copilot_use_acp else make_limited_brain(cfg))
    return brain_full, brain_limited, brain_copilot


def _start_gateway_thread(cfg: Config, log: logging.Logger) -> None:
    """Avvia il voice gateway (app Android) in un thread daemon, se abilitato."""
    if not cfg.gateway_enabled:
        return
    import threading

    from callbridge.voice_gateway import run_gateway

    def _run() -> None:
        try:
            run_gateway(cfg)
        except Exception as e:  # noqa: BLE001 - non far cadere il processo
            log.error("Voice gateway terminato con errore: %s", e)

    threading.Thread(target=_run, name="voice-gateway", daemon=True).start()
    log.info("Voice gateway avviato (ws://%s:%d)", cfg.gateway_host, cfg.gateway_port)


def _build_ptt(cfg: Config, log: logging.Logger):
    """Costruisce overlay + copilota + manager PTT (senza avviare nulla).

    Separato da `_run_ptt_mainloop` cosi' `_cmd_all` puo' passare manager e
    copilota al control server (endpoint /session/* e /copilot/* della GUI)
    PRIMA di bloccarsi sul mainloop tkinter.
    """
    from callbridge.ptt import PushToTalkManager
    from callbridge.ptt_overlay import BrainOverlay

    brain_full, brain_limited, brain_copilot = _build_brains(cfg, log)
    # Scalda l'agente ACP in background: cosi' il PRIMO F1 non paga i ~65s di
    # avvio agente (tool/MCP) -> prima risposta rapida invece che lunghissima.
    if hasattr(brain_full, "warm_up"):
        import threading
        threading.Thread(target=brain_full.warm_up, name="acp-warmup", daemon=True).start()
        log.info("Warm-up agente ACP avviato in background")
    # L'overlay (tkinter) DEVE girare sul thread principale: gli prendiamo il
    # mainloop. Hotkey/sessioni girano su thread separati e aggiornano lo stato.
    overlay = BrainOverlay()
    copilot = None
    if brain_copilot is not None:
        from callbridge.copilot import CopilotController
        copilot = CopilotController(cfg, brain_copilot, overlay)
    manager = PushToTalkManager(cfg, brain_full, brain_limited,
                                overlay=overlay, copilot=copilot)
    return overlay, manager, copilot


def _run_ptt_mainloop(cfg: Config, log: logging.Logger, prebuilt=None) -> None:
    """PTT ricco (overlay + F1/F2/F3) sul thread principale (bloccante)."""
    overlay, manager, copilot = prebuilt or _build_ptt(cfg, log)
    manager.start()
    print(f"Push-to-talk: {cfg.push_to_talk_hotkey}=agente completo (casse), "
          f"{cfg.push_to_talk_hotkey_fullduplex}=completo (cuffie), "
          f"{cfg.push_to_talk_hotkey_limited}=limitato"
          + (f", {cfg.push_to_talk_hotkey_copilot}=copilota" if copilot else "")
          + ". Ctrl+C per uscire.")
    try:
        overlay.mainloop()  # bloccante (thread principale)
    except KeyboardInterrupt:
        print("\nInterrotto dall'utente.")
        manager.stop()


def _cmd_ptt(cfg: Config) -> None:
    """Solo voce: push-to-talk + voice gateway (senza control server)."""
    log = logging.getLogger("callbridge")
    _start_gateway_thread(cfg, log)
    _run_ptt_mainloop(cfg, log)


def _cmd_all(cfg: Config) -> None:
    """Istanza unica: control server (chiamate) + voice gateway (app) + PTT.

    Tutto nello stesso processo, in sessione utente (il PTT richiede hotkey,
    audio e overlay). Il control server gira in un thread (Flask), con il suo
    PTT interno disattivato (`start_ptt=False`) per non duplicare le hotkey;
    il gateway in un altro thread; il PTT ricco prende il thread principale.
    """
    import threading

    from callbridge.control_server import run_server

    log = logging.getLogger("callbridge")

    # Il PTT viene costruito PRIMA del control server: cosi' gli endpoint
    # /session/* e /copilot/* della GUI operano sulla stessa istanza delle
    # hotkey (overlay incluso), non su un duplicato.
    prebuilt = _build_ptt(cfg, log)
    overlay, manager, copilot = prebuilt

    def _serve() -> None:
        try:
            run_server(cfg, start_ptt=False, ptt=manager, copilot=copilot)
        except Exception as e:  # noqa: BLE001 - non far cadere il processo
            log.error("Control server terminato con errore: %s", e)

    threading.Thread(target=_serve, name="control-server", daemon=True).start()
    log.info("Control server avviato (http://%s:%d)", cfg.control_host, cfg.control_port)

    # Keep-alive modelli Handy: precarica all'avvio e ripinga periodicamente, cosi'
    # restano SEMPRE in VRAM (niente unload da inattivita' a 900s -> niente ricarica
    # lenta quando parte la conversazione col PTT).
    def _models_keepalive() -> None:
        import time

        from callbridge.handy_client import ensure_models_loaded
        while True:
            ensure_models_loaded(cfg, stt_model=cfg.default_stt_model, tts=True)
            time.sleep(600)  # < idle_unload (900s)

    threading.Thread(target=_models_keepalive, name="models-keepalive", daemon=True).start()
    log.info("Keep-alive modelli Handy avviato (precarico + ping ogni 600s)")

    _start_gateway_thread(cfg, log)
    _run_ptt_mainloop(cfg, log, prebuilt=prebuilt)


def main() -> None:
    _setup_logging()
    parser = argparse.ArgumentParser(description="Call-bridge — agente telefonico AI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("devices", help="elenca i device audio HFP rilevati")
    sub.add_parser("ping", help="verifica la connessione con l'app Android")
    p_call = sub.add_parser("call", help="chiama un numero e avvia la conversazione")
    p_call.add_argument("number", help="numero da chiamare, es. +39333xxxxxxx")
    sub.add_parser("answer", help="attende una chiamata in arrivo e risponde")
    sub.add_parser("serve", help="avvia il server di controllo dell'orchestrator")
    sub.add_parser("ptt", help="avvia solo il push-to-talk (hotkey)")
    sub.add_parser("gateway", help="avvia il voice gateway per l'app Android (WebSocket)")
    sub.add_parser("all", help="istanza unica: control server + voice gateway + push-to-talk")
    args = parser.parse_args()

    cfg = Config.load()

    if args.cmd == "devices":
        _cmd_devices()
    elif args.cmd == "ping":
        _cmd_ping(cfg)
    elif args.cmd == "call":
        _cmd_call(cfg, args.number)
    elif args.cmd == "answer":
        _cmd_answer(cfg)
    elif args.cmd == "serve":
        _cmd_serve(cfg)
    elif args.cmd == "ptt":
        _cmd_ptt(cfg)
    elif args.cmd == "gateway":
        from callbridge.voice_gateway import run_gateway
        run_gateway(cfg)
    elif args.cmd == "all":
        _cmd_all(cfg)


if __name__ == "__main__":
    main()
