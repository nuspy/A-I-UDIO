"""Blueprint /config — lettura e modifica della configurazione dalla GUI.

  GET /config  -> {"config": {...}, "restart_required_fields": [...]}
  PUT /config  {"updates": {campo: valore, ...}}
               -> {"applied": [...], "requires_restart": [...], "rejected": {...}}

I campi "hot" vengono mutati in-place sulla Config condivisa (i moduli tengono
un riferimento all'oggetto, quindi vedono subito il nuovo valore); tutto viene
comunque salvato su config.json. I campi in RESTART_REQUIRED hanno effetto
solo al riavvio del processo (hotkey gia' registrate, server gia' bindati...):
la GUI mostra il banner "riavvio necessario".
"""
from __future__ import annotations

import logging
from dataclasses import fields

from flask import Blueprint, current_app, jsonify, request

from .config import Config

log = logging.getLogger("callbridge.api.config")

bp = Blueprint("config", __name__)

# Campi letti UNA VOLTA all'avvio (registrazione hotkey, bind dei server,
# costruzione dei cervelli/thread): cambiarli richiede il restart del main.
RESTART_REQUIRED = {
    "control_host", "control_port", "control_auth_token",
    "gateway_enabled", "gateway_host", "gateway_port", "gateway_auth_token",
    "gateway_media_port",
    "push_to_talk_enabled", "push_to_talk_hotkey",
    "push_to_talk_hotkey_fullduplex", "push_to_talk_hotkey_limited",
    "push_to_talk_hotkey_copilot",
    "copilot_enabled", "copilot_use_acp",
    "hermes_mode", "hermes_base_url",
    "acp_enabled", "acp_wsl_distro", "acp_wsl_command", "acp_cwd",
    "call_transport",
}

_FIELDS = {f.name: f for f in fields(Config)}


def _coerce(name: str, value, current):
    """Porta `value` al tipo del campo; ValueError se incompatibile."""
    if value is None:
        # ammesso solo per i campi che oggi sono None o device/modello opzionali
        return None
    if isinstance(current, bool):
        if isinstance(value, bool):
            return value
        raise ValueError("atteso booleano")
    if isinstance(current, int) and not isinstance(current, bool):
        if isinstance(value, bool):
            raise ValueError("atteso intero")
        return int(value)
    if isinstance(current, float):
        return float(value)
    if isinstance(current, str):
        if not isinstance(value, str):
            raise ValueError("attesa stringa")
        return value
    # campi attualmente None (es. device opzionali): accetta int o str
    if isinstance(value, (int, str, float)):
        return value
    raise ValueError("tipo non gestito")


@bp.get("/config")
def config_get():
    cfg = current_app.config["CB_CONFIG"]
    return jsonify({
        "config": cfg.as_dict(),
        "restart_required_fields": sorted(RESTART_REQUIRED),
    })


@bp.put("/config")
def config_put():
    cfg = current_app.config["CB_CONFIG"]
    body = request.get_json(silent=True) or {}
    updates = body.get("updates")
    if not isinstance(updates, dict) or not updates:
        return jsonify({"error": "campo 'updates' mancante o vuoto"}), 400

    applied: list[str] = []
    requires_restart: list[str] = []
    rejected: dict[str, str] = {}
    for name, value in updates.items():
        f = _FIELDS.get(name)
        if f is None:
            rejected[name] = "campo sconosciuto"
            continue
        current = getattr(cfg, name)
        try:
            coerced = _coerce(name, value, current)
        except (ValueError, TypeError) as e:
            rejected[name] = str(e)
            continue
        if coerced == current:
            continue  # nessun cambiamento
        setattr(cfg, name, coerced)
        applied.append(name)
        if name in RESTART_REQUIRED:
            requires_restart.append(name)

    if applied:
        cfg.save()
        log.info("Config aggiornata dalla GUI: %s%s", ", ".join(applied),
                 f" (riavvio per: {', '.join(requires_restart)})"
                 if requires_restart else "")
    status = 200 if not rejected or applied else 400
    return jsonify({
        "applied": applied,
        "requires_restart": requires_restart,
        "rejected": rejected,
    }), status
