"""Overlay del push-to-talk: piccola finestra con icona cervello 🧠.

Analoga all'overlay di dettatura di Handy, ma per il dialogo con Hermes.
Due stati:
  - "listening": blu fisso  -> il sistema ascolta l'utente
  - "speaking":  viola pulsante -> Hermes (TTS) sta parlando
  - "hidden":    finestra nascosta (nessuna sessione attiva)

Deve girare sul THREAD PRINCIPALE (tkinter non e' thread-safe): `main.py`
crea l'overlay e chiama `mainloop()`. Gli altri thread cambiano stato solo
tramite `set_state_fn()` (assegnazione di un callable, letta dal tick di tk).
Se tkinter non e' disponibile, l'overlay diventa un no-op silenzioso.
"""

from __future__ import annotations

import logging
import math
import queue
from collections.abc import Callable

log = logging.getLogger("callbridge.ptt.overlay")

try:
    import tkinter as tk
    _TK_OK = True
except Exception as e:  # noqa: BLE001 - ambiente senza Tk
    log.warning("tkinter non disponibile, overlay disattivato: %s", e)
    _TK_OK = False

_BLUE = "#2563eb"    # ascolto
_AMBER = "#d97706"   # reasoning (Hermes elabora)
_PURPLE = "#7c3aed"  # Hermes parla
_W, _H = 150, 96

# Icona + colore + testo per stato.
_STATES = {
    "listening": ("🧠", _BLUE, "In ascolto"),
    "reasoning": ("💭", _AMBER, "Elaboro…"),
    "speaking": ("🗣️", _PURPLE, "Hermes parla"),
}


class BrainOverlay:
    """Finestrella sempre-in-primo-piano con l'icona cervello."""

    def __init__(self) -> None:
        # Stato corrente fornito dall'esterno: "hidden" | "listening" | "speaking".
        self.state_fn: Callable[[], str] = lambda: "hidden"
        self._root = None
        self._label = None
        self._status = None
        self._frame = 0
        self._visible = False
        # Comandi da eseguire sul thread Tk (es. aprire/aggiornare la finestra
        # copilota): i thread di lavoro accodano qui, il _tick li esegue.
        self._cmd_queue: queue.Queue[Callable[[], None]] = queue.Queue()

    def set_state_fn(self, fn: Callable[[], str]) -> None:
        """Imposta la sorgente di stato (chiamabile da qualsiasi thread)."""
        self.state_fn = fn

    def post(self, fn: Callable[[], None]) -> None:
        """Esegue `fn` sul thread Tk (thread-safe). No-op se Tk assente."""
        if _TK_OK:
            self._cmd_queue.put(fn)
        else:
            log.debug("post() ignorato: Tk non disponibile")

    def get_root(self):
        """Ritorna il root Tk (disponibile dentro un `post`, non prima)."""
        return self._root

    # --- ciclo di vita (thread principale) -------------------------------

    def mainloop(self) -> None:
        if not _TK_OK:
            # Fallback: blocca senza UI cosi' il processo PTT resta vivo.
            import time
            while True:
                time.sleep(1.0)
            return

        self._root = tk.Tk()
        self._root.overrideredirect(True)         # senza bordi/barra
        self._root.attributes("-topmost", True)
        try:
            self._root.attributes("-alpha", 0.0)  # parte invisibile
        except tk.TclError:
            pass
        self._root.configure(bg=_BLUE)

        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        x = (sw - _W) // 2
        y = sh - _H - 70
        self._root.geometry(f"{_W}x{_H}+{x}+{y}")

        self._label = tk.Label(
            self._root, text="🧠", bg=_BLUE, fg="white",
            font=("Segoe UI Emoji", 40),
        )
        self._label.pack(pady=(10, 0))
        self._status = tk.Label(
            self._root, text="", bg=_BLUE, fg="white",
            font=("Segoe UI", 9),
        )
        self._status.pack()

        self._root.withdraw()  # nascosta finche' non parte una sessione
        self._tick()
        self._root.mainloop()

    # --- aggiornamento periodico ----------------------------------------

    def _tick(self) -> None:
        # Esegue i comandi accodati da altri thread (sul thread Tk).
        while True:
            try:
                self._cmd_queue.get_nowait()()
            except queue.Empty:
                break
            except Exception:  # noqa: BLE001 - un comando non deve fermare il tick
                log.exception("Comando overlay fallito")

        try:
            state = self.state_fn() or "hidden"
        except Exception:  # noqa: BLE001 - state_fn puo' riferire a sessioni morte
            state = "hidden"

        if state == "hidden":
            if self._visible:
                self._root.withdraw()
                self._visible = False
        else:
            if not self._visible:
                self._root.deiconify()
                self._root.attributes("-topmost", True)
                self._visible = True

            icon, color, txt = _STATES.get(state, _STATES["listening"])
            if state == "listening":
                alpha = 0.93  # fisso mentre ascolta
            else:
                # reasoning e speaking: pulsazione dell'opacita'
                alpha = 0.6 + 0.4 * (0.5 + 0.5 * math.sin(self._frame / 3.0))

            self._root.configure(bg=color)
            self._label.configure(bg=color, text=icon)
            self._status.configure(bg=color, text=txt)
            try:
                self._root.attributes("-alpha", alpha)
            except tk.TclError:
                pass

        self._frame += 1
        self._root.after(80, self._tick)
