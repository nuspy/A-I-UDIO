"""Bridge media per l'app Android (Task #21).

Piccolo server HTTP che serve all'app i file generati da Hermes (immagini/video)
tramite URL, invece di mandarli inline sul WebSocket (molto meglio per i video,
e necessario per il salvataggio locale + lo streaming con seek).

Flusso:
  - Hermes include nel testo di risposta un tag `[[media:image:SRC]]` o
    `[[media:video:SRC]]` (SRC = path locale o URL). Vedi voice_gateway.py.
  - Il gateway registra il file qui (`register_file`) e manda all'app
    `{type:"media", kind, token, port}`. L'app scarica da
    `http://<host>:<port>/media/<token>`.
  - L'app puo' anche inviare un'immagine: viene salvata con `save_incoming_image`
    e il path passato a Hermes nell'enunciato successivo.
"""
from __future__ import annotations

import base64
import logging
import mimetypes
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("callbridge.media")

_REGISTRY: dict[str, str] = {}
_LOCK = threading.Lock()
_INCOMING_DIR = Path(os.environ.get("TEMP", "/tmp")) / "callapicall_media"


def _to_local_path(src: str) -> str | None:
    """Risolve SRC in un path leggibile dall'orchestratore Windows.

    Accetta path Windows (E:\\...), path WSL (/home/...) mappati su UNC
    \\\\wsl.localhost\\Ubuntu\\..., o file:// .
    """
    if src.startswith("file://"):
        src = src[7:]
    p = Path(src)
    if p.is_file():
        return str(p)
    if src.startswith("/"):  # path WSL -> UNC
        for distro in ("Ubuntu", "Ubuntu-22.04", "Ubuntu-24.04"):
            unc = Path(rf"\\wsl.localhost\{distro}") / src.lstrip("/")
            if unc.is_file():
                return str(unc)
            unc2 = Path(rf"\\wsl$\{distro}") / src.lstrip("/")
            if unc2.is_file():
                return str(unc2)
    return None


def register_file(src: str) -> str | None:
    """Registra un file (path locale/WSL/URL già risolto) e ritorna un token."""
    path = _to_local_path(src)
    if not path:
        return None
    token = uuid.uuid4().hex
    with _LOCK:
        _REGISTRY[token] = path
    return token


def get_path(token: str) -> str | None:
    with _LOCK:
        return _REGISTRY.get(token)


def save_incoming_image(data_b64: str, mime: str) -> str:
    """Salva un'immagine ricevuta dall'app, ritorna il path locale."""
    _INCOMING_DIR.mkdir(parents=True, exist_ok=True)
    ext = mimetypes.guess_extension(mime or "image/jpeg") or ".jpg"
    fn = _INCOMING_DIR / f"in_{uuid.uuid4().hex}{ext}"
    fn.write_bytes(base64.b64decode(data_b64))
    return str(fn)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:  # silenzia il log di default
        pass

    def _send_headers(self, status, ctype, length, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def do_GET(self) -> None:
        if not self.path.startswith("/media/"):
            self.send_error(404)
            return
        token = self.path[len("/media/"):].split("?")[0]
        path = get_path(token)
        if not path or not os.path.isfile(path):
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        size = os.path.getsize(path)
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            start_s, _, end_s = rng[6:].partition("-")
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else size - 1
            end = min(end, size - 1)
            length = max(end - start + 1, 0)
            self._send_headers(206, ctype, length,
                               {"Content-Range": f"bytes {start}-{end}/{size}"})
            self._stream(path, start, length)
        else:
            self._send_headers(200, ctype, size)
            self._stream(path, 0, size)

    def _stream(self, path, start, length):
        try:
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    block = f.read(min(65536, remaining))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError):
            pass  # l'app ha chiuso (es. seek/stop del player)


def start_media_server(host: str, port: int) -> None:
    """Avvia il server HTTP dei media in un thread daemon."""
    srv = ThreadingHTTPServer((host, port), _Handler)
    threading.Thread(target=srv.serve_forever, name="media-http", daemon=True).start()
    log.info("Media server HTTP su http://%s:%d/media/<token>", host, port)
