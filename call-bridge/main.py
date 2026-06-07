"""Entrypoint del call-bridge — agente telefonico AI (host Windows).

Comandi:
  python main.py devices        elenca i device audio HFP rilevati
  python main.py ping           verifica la connessione con l'app Android
  python main.py call <numero>  chiama un numero e avvia la conversazione
  python main.py answer         attende una chiamata in arrivo e risponde
  python main.py serve          avvia il server di controllo (API per Hermes/skill)
  python main.py ptt            push-to-talk (hotkey) + voice gateway per l'app Android
  python main.py gateway        avvia solo il voice gateway (WebSocket per l'app Android)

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


def _cmd_ptt(cfg: Config) -> None:
    from callbridge.acp_client import AcpAgentClient
    from callbridge.hermes_client import HermesClient
    from callbridge.ptt import PushToTalkManager
    from callbridge.ptt_overlay import BrainOverlay

    log = logging.getLogger("callbridge")

    # Cervello COMPLETO (F1/F2): agente Hermes via ACP (con tool/azioni), se
    # abilitato; altrimenti fallback al modello scelto da hermes_mode.
    if cfg.acp_enabled:
        log.info("Push-to-talk: agente completo via ACP (%s)", cfg.acp_wsl_distro)
        brain_full = AcpAgentClient(cfg)
    elif cfg.hermes_mode == "http":
        brain_full = HermesClient(cfg)
    else:
        brain_full = StubHermes()

    # Cervello LIMITATO (F3, simulazione telefonate): phone server / stub.
    if cfg.hermes_mode == "http":
        brain_limited = HermesClient(cfg)
    else:
        brain_limited = StubHermes()

    # Voice gateway per l'app Android: parte insieme al PTT (stesso processo,
    # thread daemon) cosi' e' sempre attivo quando l'app principale e' attiva
    # ed e' supervisionato/riavviato insieme da run-ptt.ps1. Non usa
    # hotkey/overlay/audio locale: dialoga solo via WebSocket con Handy/Hermes.
    if cfg.gateway_enabled:
        import threading

        from callbridge.voice_gateway import run_gateway

        def _gateway_thread() -> None:
            try:
                run_gateway(cfg)
            except Exception as e:  # noqa: BLE001 - non far cadere il PTT
                log.error("Voice gateway terminato con errore: %s", e)

        threading.Thread(target=_gateway_thread, name="voice-gateway", daemon=True).start()
        log.info("Voice gateway avviato (ws://%s:%d)", cfg.gateway_host, cfg.gateway_port)

    # L'overlay (tkinter) DEVE girare sul thread principale: lo creiamo qui e
    # cediamo il thread principale al suo mainloop. Le hotkey/sessioni girano
    # su thread separati e aggiornano solo lo stato dell'overlay.
    overlay = BrainOverlay()
    manager = PushToTalkManager(cfg, brain_full, brain_limited, overlay=overlay)
    manager.start()
    print(f"Push-to-talk: {cfg.push_to_talk_hotkey}=agente completo (casse), "
          f"{cfg.push_to_talk_hotkey_fullduplex}=completo (cuffie), "
          f"{cfg.push_to_talk_hotkey_limited}=limitato. Ctrl+C per uscire.")
    try:
        overlay.mainloop()  # bloccante (thread principale)
    except KeyboardInterrupt:
        print("\nInterrotto dall'utente.")
        manager.stop()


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


if __name__ == "__main__":
    main()
