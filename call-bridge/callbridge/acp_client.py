"""Client verso l'agente Hermes COMPLETO via ACP (Agent Client Protocol).

A differenza di `HermesClient` (che parla col phone-server limitato su HTTP),
questo dialoga con l'**agente completo** — quello con tutti i tool/azioni
(calendario, ricerche, fatture, ecc.). Lancia `hermes acp` in WSL e scambia
JSON-RPC newline-delimited sullo stdio del processo.

Espone `respond(text) -> Iterator[str]` (stessa firma di StubHermes /
HermesSession), quindi `StreamingSession` lo usa come "cervello" senza modifiche.

Flusso ACP (validato): initialize -> session/new -> session/prompt; gli update
`agent_message_chunk` portano il testo della risposta in streaming. Le richieste
inverse dell'agente vengono gestite: `session/request_permission` -> auto-allow
(autonomia), `fs/*` e `terminal/*` -> declinate (l'agente usa i propri tool).
"""
from __future__ import annotations

import json
import logging
import queue
import subprocess
import threading
import time
from collections.abc import Iterator

from .config import Config

log = logging.getLogger("callbridge.acp")


class AcpAgentClient:
    """Connessione persistente all'agente Hermes completo via ACP/stdio."""

    def __init__(self, config: Config) -> None:
        self.cfg = config
        self._proc: subprocess.Popen[str] | None = None
        self._inbox: "queue.Queue[dict]" = queue.Queue()
        self._next_id = 0
        self._session_id: str | None = None
        self._started = False
        self._lock = threading.Lock()        # un prompt per volta sulla sessione
        self._start_lock = threading.Lock()  # serializza gli avvii (warm-up/respond)
        self._last_fail = 0.0                 # cooldown dopo un avvio fallito

    # --- ciclo di vita ----------------------------------------------------

    def warm_up(self) -> None:
        """Avvia l'agente in anticipo (best-effort), cosi' i ~90s di startup
        (caricamento tool/MCP) avvengono una volta sola e non alla prima voce."""
        self._ensure_started()

    @property
    def is_ready(self) -> bool:
        """True se l'agente e' avviato e il processo WSL e' vivo (per /diag/acp)."""
        return self._started and self._proc is not None and self._proc.poll() is None

    def _start_locked(self) -> None:
        cmd = ["wsl.exe", "-d", self.cfg.acp_wsl_distro, "--",
               "bash", "-lc", self.cfg.acp_wsl_command]
        log.info("ACP: avvio agente (%s) — puo' richiedere fino a %.0fs",
                 self.cfg.acp_wsl_distro, self.cfg.acp_init_timeout_s)
        self._proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
        )
        self._inbox = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._stderr_reader, daemon=True).start()

        init = self._rpc("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}},
            "clientInfo": {"name": "callapicall", "version": "0.1"},
        }, timeout=self.cfg.acp_init_timeout_s)
        if init is None:
            raise RuntimeError("ACP initialize fallito/timeout")
        sess = self._rpc("session/new", {"cwd": self.cfg.acp_cwd, "mcpServers": []},
                         timeout=self.cfg.acp_init_timeout_s)
        self._session_id = str((sess or {}).get("sessionId") or "").strip()
        if not self._session_id:
            raise RuntimeError("ACP session/new senza sessionId")
        self._started = True
        log.info("ACP: sessione agente pronta (%s)", self._session_id)

    def _ensure_started(self) -> bool:
        if self._started and self._proc is not None and self._proc.poll() is None:
            return True
        # Cooldown: dopo un avvio fallito non ritentare ad ogni enunciato
        # (ogni tentativo costa fino a acp_init_timeout_s).
        if time.monotonic() - self._last_fail < 30.0:
            return False
        with self._start_lock:
            if self._started and self._proc is not None and self._proc.poll() is None:
                return True
            self.close()
            try:
                self._start_locked()
                return True
            except Exception as e:  # noqa: BLE001 - agente non avviabile
                log.error("ACP: avvio agente fallito: %s", e)
                self._last_fail = time.monotonic()
                return False

    def close(self) -> None:
        self._started = False
        self._session_id = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3.0)
            except Exception:  # noqa: BLE001
                pass
            self._proc = None

    def end(self) -> None:
        """Compat con l'interfaccia delle sessioni: la sessione ACP e'
        persistente (mantiene il contesto), quindi qui non si chiude nulla."""
        return None

    # --- I/O di basso livello --------------------------------------------

    def _reader(self) -> None:
        assert self._proc and self._proc.stdout
        for line in self._proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self._inbox.put(json.loads(line))
            except Exception:  # noqa: BLE001 - riga non-JSON (log dell'agente)
                pass

    def _stderr_reader(self) -> None:
        assert self._proc and self._proc.stderr
        for line in self._proc.stderr:
            log.debug("acp[stderr] %s", line.rstrip())

    def _nid(self) -> int:
        self._next_id += 1
        return self._next_id

    def _send(self, method: str, params: dict, mid: int | None = None) -> None:
        obj: dict = {"jsonrpc": "2.0", "method": method, "params": params}
        if mid is not None:
            obj["id"] = mid
        self._proc.stdin.write(json.dumps(obj) + "\n")  # type: ignore[union-attr]
        self._proc.stdin.flush()  # type: ignore[union-attr]

    def _reply(self, mid, result=None, error=None) -> None:
        obj: dict = {"jsonrpc": "2.0", "id": mid}
        if error is not None:
            obj["error"] = error
        else:
            obj["result"] = result
        self._proc.stdin.write(json.dumps(obj) + "\n")  # type: ignore[union-attr]
        self._proc.stdin.flush()  # type: ignore[union-attr]

    def _handle_reverse(self, msg: dict) -> bool:
        """Gestisce le richieste inverse dell'agente. True se gestita."""
        method = msg.get("method")
        mid = msg.get("id")
        if method == "session/request_permission":
            opts = (msg.get("params") or {}).get("options") or []
            allow = next(
                (o for o in opts
                 if "allow" in str(o.get("kind", "")).lower()
                 or "allow" in str(o.get("optionId", "")).lower()),
                None,
            )
            if allow:
                self._reply(mid, {"outcome": {"outcome": "selected",
                                              "optionId": allow.get("optionId")}})
            else:
                self._reply(mid, {"outcome": {"outcome": "cancelled"}})
            return True
        if method and (method.startswith("fs/") or method.startswith("terminal/")):
            # Il client non fornisce fs/terminal: l'agente usa i propri tool.
            self._reply(mid, error={"code": -32601,
                                    "message": "client non fornisce fs/terminal"})
            return True
        return False

    def _rpc(self, method: str, params: dict, timeout: float):
        """Richiesta bloccante: ritorna `result` (gestendo le richieste inverse
        e ignorando gli update); None su errore/timeout/processo morto."""
        rid = self._nid()
        self._send(method, params, mid=rid)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._proc is None or self._proc.poll() is not None:
                return None
            try:
                msg = self._inbox.get(timeout=0.1)
            except queue.Empty:
                continue
            if msg.get("method") == "session/update":
                continue  # nessun testo da raccogliere durante init/new
            if self._handle_reverse(msg):
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    log.error("ACP %s: %s", method, msg["error"])
                    return None
                return msg.get("result")
        log.warning("ACP: timeout su %s", method)
        return None

    # --- API "cervello" ---------------------------------------------------

    def respond(self, text: str, preamble: str | None = None) -> Iterator[str]:
        """Invia l'enunciato all'agente e yielda i chunk di risposta (testo).

        `preamble` sovrascrive il preambolo vocale di default (usato es. dal
        copilota, che ha istruzioni diverse). None = `cfg.acp_voice_preamble`.

        Se il chiamante abbandona l'iteratore (barge-in/stop) o si va in
        timeout, il turno viene CANCELLATO lato agente (`session/cancel`):
        senza, i chunk del turno vecchio (che non hanno un id di richiesta)
        finirebbero pronunciati nel turno successivo.
        """
        with self._lock:
            if not self._ensure_started():
                return
            self._drain_stale()
            pre = self.cfg.acp_voice_preamble if preamble is None else preamble
            prompt_text = (pre or "") + text
            rid = self._nid()
            self._send("session/prompt", {
                "sessionId": self._session_id,
                "prompt": [{"type": "text", "text": prompt_text}],
            }, mid=rid)

            finished = False
            try:
                deadline = time.monotonic() + self.cfg.acp_response_timeout_s
                while time.monotonic() < deadline:
                    if self._proc is None or self._proc.poll() is not None:
                        log.error("ACP: processo terminato durante la risposta")
                        finished = True
                        return
                    try:
                        msg = self._inbox.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if msg.get("method") == "session/update":
                        upd = (msg.get("params") or {}).get("update") or {}
                        if upd.get("sessionUpdate") == "agent_message_chunk":
                            content = upd.get("content") or {}
                            t = str(content.get("text") or "") if isinstance(content, dict) else ""
                            if t:
                                yield t
                        continue
                    if self._handle_reverse(msg):
                        continue
                    if msg.get("id") == rid:
                        if "error" in msg:
                            log.error("ACP prompt: %s", msg["error"])
                        finished = True
                        return  # fine turno (stopReason)
                log.warning("ACP: timeout risposta dopo %.0fs",
                            self.cfg.acp_response_timeout_s)
            finally:
                if not finished:
                    self._cancel_turn(rid)

    def _drain_stale(self) -> None:
        """Scarta update/risposte rimasti in coda da un turno precedente
        (rispondendo comunque alle eventuali richieste inverse)."""
        n = 0
        try:
            while True:
                msg = self._inbox.get_nowait()
                if not self._handle_reverse(msg):
                    n += 1
        except queue.Empty:
            pass
        if n:
            log.debug("ACP: scartati %d messaggi stantii del turno precedente", n)

    def _cancel_turn(self, rid: int) -> None:
        """Turno abbandonato (barge-in/stop/timeout): chiede all'agente di
        interrompere e attende (breve) la chiusura del prompt in corso."""
        try:
            self._send("session/cancel", {"sessionId": self._session_id})
        except Exception as e:  # noqa: BLE001 - processo morto
            log.debug("ACP cancel: %s", e)
            return
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if self._proc is None or self._proc.poll() is not None:
                return
            try:
                msg = self._inbox.get(timeout=0.1)
            except queue.Empty:
                continue
            if self._handle_reverse(msg):
                continue
            if msg.get("id") == rid:
                return  # stopReason (cancelled): turno chiuso pulito
