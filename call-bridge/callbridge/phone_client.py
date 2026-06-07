"""Client HTTP per l'app Android di controllo chiamate.

Mappa 1:1 la REST API esposta da `ControlService` (vedi android-controller/).
"""

from __future__ import annotations

import logging

import requests

from .config import Config

log = logging.getLogger("callbridge.phone")


class PhoneError(RuntimeError):
    """Errore di comunicazione o di azione col telefono."""


class PhoneControlClient:
    """Telecomando del telefono gateway: componi / rispondi / riaggancia / stato."""

    def __init__(self, config: Config, timeout: float = 10.0) -> None:
        self._base = config.base_url()
        self._timeout = timeout
        self._headers = {"Authorization": f"Bearer {config.auth_token}"}

    def _get(self, path: str) -> dict:
        return self._request("GET", path)

    def _post(self, path: str, body: dict | None = None) -> dict:
        return self._request("POST", path, body)

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        url = f"{self._base}{path}"
        try:
            resp = requests.request(
                method, url, json=body, headers=self._headers, timeout=self._timeout
            )
        except requests.RequestException as e:
            raise PhoneError(f"{method} {path}: connessione fallita ({e})") from e

        try:
            data = resp.json()
        except ValueError:
            data = {"raw": resp.text}

        if not resp.ok:
            raise PhoneError(f"{method} {path}: {resp.status_code} {data}")
        return data

    # --- API pubblica -----------------------------------------------------

    def health(self) -> bool:
        """True se il servizio sul telefono risponde."""
        try:
            return self._get("/health").get("status") == "ok"
        except PhoneError:
            return False

    def status(self) -> dict:
        """Stato chiamata: {'state': 'IDLE|RINGING|OFFHOOK', 'number': ..., 'since': ...}."""
        return self._get("/status")

    def call(self, number: str) -> dict:
        """Avvia una chiamata cellulare verso `number`."""
        log.info("call -> %s", number)
        return self._post("/call", {"number": number})

    def answer(self) -> dict:
        """Risponde alla chiamata in arrivo."""
        log.info("answer")
        return self._post("/answer")

    def hangup(self) -> dict:
        """Termina la chiamata corrente."""
        log.info("hangup")
        return self._post("/hangup")
