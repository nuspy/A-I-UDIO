"""Blueprint /components/* — stato e controllo dei componenti dalla GUI.

  GET  /components/status                stato di main/gateway/handy/hermes/avatar
  POST /components/main/restart          exit(42) -> il supervisore run-ptt rilancia
  POST /components/main/stop             sentinella ptt.stop + exit -> resta giu'
  POST /components/handy/start|stop|restart    (richiede handy_exe_path)
  POST /components/hermes/start|stop|restart   (richiede hermes_*_cmd)
  POST /components/gateway/restart       -> 409 restart_main_instead (v1)

Stati: running | loading | stopping | blocked | error | stopped.

"main" e' il processo che ospita QUESTO server: stop/restart rispondono prima
di uscire (threading.Timer), e la ripartenza e' compito del supervisore
run-ptt.ps1. Quando il main e' giu' la GUI usa i comandi Tauri locali
(supervisor.rs) come fallback.
"""
from __future__ import annotations

import logging
import os
import socket
import subprocess
import threading
from pathlib import Path

import requests
from flask import Blueprint, current_app, jsonify

log = logging.getLogger("callbridge.api.components")

bp = Blueprint("components", __name__)

# Exit code convenzionale del restart richiesto dalla GUI (visibile nel
# ptt-supervisor.log per distinguerlo da un crash).
RESTART_EXIT_CODE = 42

# Sentinella letta da run-ptt.ps1: finche' esiste, il supervisore NON rilancia.
STOP_SENTINEL = Path(__file__).resolve().parents[1] / "ptt.stop"


def _cfg():
    return current_app.config["CB_CONFIG"]


def _tcp_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _handy_status(cfg) -> dict:
    try:
        health = requests.get(f"{cfg.handy_base_url()}/health", timeout=2)
        if not health.ok:
            return {"state": "error", "detail": f"health HTTP {health.status_code}"}
    except requests.RequestException as e:
        return {"state": "stopped", "detail": str(e)}
    try:
        models = requests.get(f"{cfg.handy_base_url()}/models/status", timeout=5).json()
    except (requests.RequestException, ValueError):
        models = None
    return {"state": "running", "models": models}


def _hermes_status(cfg) -> dict:
    if cfg.acp_enabled:
        # Modalita' agente ACP: lo stato utile e' quello dell'agente WSL.
        ptt = current_app.config.get("CB_PTT")
        brain = getattr(ptt, "brain_full", None) if ptt else None
        ready = bool(getattr(brain, "is_ready", False))
        return {"state": "running" if ready else "stopped",
                "mode": "acp",
                "detail": None if ready else "agente ACP non avviato (warm-up?)"}
    try:
        resp = requests.get(f"{cfg.hermes_base_url}/health", timeout=3)
        return {"state": "running" if resp.ok else "error", "mode": "http",
                "detail": None if resp.ok else f"HTTP {resp.status_code}"}
    except requests.Timeout:
        return {"state": "blocked", "mode": "http", "detail": "health in timeout"}
    except requests.RequestException as e:
        return {"state": "stopped", "mode": "http", "detail": str(e)}


@bp.get("/components/status")
def components_status():
    cfg = _cfg()
    ptt = current_app.config.get("CB_PTT")
    avatar = current_app.config.get("CB_AVATAR")
    avatar_running = bool(avatar is not None and avatar._proc is not None
                          and avatar._proc.poll() is None)
    session = ptt.session_state() if ptt is not None else None
    return jsonify({
        "main": {"state": "running", "pid": os.getpid(),
                 "stopping": STOP_SENTINEL.exists(), "session": session},
        "gateway": {
            "state": "running" if (cfg.gateway_enabled and
                                   _tcp_open("127.0.0.1", cfg.gateway_port))
            else ("stopped" if cfg.gateway_enabled else "disabled"),
            "port": cfg.gateway_port,
        },
        "handy": _handy_status(cfg),
        "hermes": _hermes_status(cfg),
        "avatar_worker": {
            "state": "running" if avatar_running else "stopped",
            "persona": getattr(avatar, "_active_persona", None)
            if avatar_running else None,
        },
    })


def _exit_soon(code: int) -> None:
    # Rispondi al client, POI esci: os._exit salta i finally/atexit, va bene
    # perche' il supervisore rilancia pulito e i thread sono tutti daemon.
    threading.Timer(0.5, os._exit, args=(code,)).start()


@bp.post("/components/main/restart")
def main_restart():
    STOP_SENTINEL.unlink(missing_ok=True)
    log.warning("Restart del main richiesto dalla GUI: exit(%d) tra 0.5s",
                RESTART_EXIT_CODE)
    _exit_soon(RESTART_EXIT_CODE)
    return jsonify({"status": "restarting"})


@bp.post("/components/main/stop")
def main_stop():
    STOP_SENTINEL.write_text("stop richiesto dalla GUI\n", encoding="utf-8")
    log.warning("Stop del main richiesto dalla GUI: sentinella %s + exit",
                STOP_SENTINEL.name)
    _exit_soon(0)
    return jsonify({"status": "stopping"})


def _run_detached(cmd: list[str]) -> None:
    subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
                     | subprocess.DETACHED_PROCESS)


@bp.post("/components/handy/<action>")
def handy_control(action: str):
    cfg = _cfg()
    if action not in ("start", "stop", "restart"):
        return jsonify({"error": "azione sconosciuta"}), 400
    if not cfg.handy_exe_path:
        return jsonify({"error": "handy_exe_path non configurato"}), 501
    exe = Path(cfg.handy_exe_path)
    if action in ("stop", "restart"):
        subprocess.run(["taskkill", "/F", "/IM", exe.name],
                       capture_output=True, timeout=15)
    if action in ("start", "restart"):
        if not exe.is_file():
            return jsonify({"error": f"eseguibile non trovato: {exe}"}), 502
        _run_detached([str(exe)])
    return jsonify({"status": "ok", "action": action})


@bp.post("/components/hermes/<action>")
def hermes_control(action: str):
    cfg = _cfg()
    if action not in ("start", "stop", "restart"):
        return jsonify({"error": "azione sconosciuta"}), 400
    cmds = []
    if action in ("stop", "restart") and cfg.hermes_stop_cmd:
        cmds.append(cfg.hermes_stop_cmd)
    if action in ("start", "restart") and cfg.hermes_start_cmd:
        cmds.append(cfg.hermes_start_cmd)
    if not cmds:
        return jsonify({"error": "hermes_start_cmd/hermes_stop_cmd non configurati"}), 501
    for cmd in cmds:
        try:
            subprocess.run(["wsl.exe", "-d", cfg.acp_wsl_distro, "--",
                            "bash", "-lc", cmd],
                           capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return jsonify({"error": f"comando in timeout: {cmd}"}), 504
    return jsonify({"status": "ok", "action": action})


@bp.post("/components/gateway/restart")
def gateway_restart():
    # run_gateway non ha uno stop-event: il riavvio del solo gateway non e'
    # possibile senza riavviare il processo. La GUI propone il restart del main.
    return jsonify({"error": "restart_main_instead",
                    "message": "il gateway vive nel processo main: "
                               "riavvia il componente main"}), 409
