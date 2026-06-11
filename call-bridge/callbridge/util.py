"""Helper condivisi della pipeline voce (code STT/TTS).

Erano replicati in streaming.py, voice_gateway.py e copilot.py: questa e'
l'unica copia.
"""
from __future__ import annotations

import queue
import threading


def drain_queue(q: "queue.Queue") -> int:
    """Svuota una coda senza bloccare; ritorna quanti elementi ha scartato."""
    n = 0
    try:
        while True:
            q.get_nowait()
            n += 1
    except queue.Empty:
        pass
    return n


def coalesce_utterances(
    q: "queue.Queue[str]",
    first: str,
    pause_s: float,
    stop: threading.Event | None = None,
) -> str:
    """Unisce gli enunciati STT ravvicinati in un solo turno.

    Lo STT spezza una frase lunga sulle pause brevi: si continua a raccogliere
    finche' non passa una pausa di silenzio credibile (`pause_s`), cosi' al
    cervello arriva UNA richiesta col testo completo.
    """
    text = first
    while stop is None or not stop.is_set():
        try:
            more = q.get(timeout=pause_s)
        except queue.Empty:
            break
        if more:
            text = f"{text} {more}".strip()
    return text
