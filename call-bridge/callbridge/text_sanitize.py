"""Sanitizzazione del testo destinato al TTS.

Quando il "cervello" e' l'agente completo via ACP, lo stream di risposta puo'
contenere materiale che NON va letto ad alta voce:
  - blocchi di ragionamento/meta: <think>...</think>, <reasoning>...</reasoning>;
  - **chiamate ai tool / azioni dell'agente**, emesse come TESTO:
        AssistantAction <function=memory> <parameter=action>add</parameter>
        <parameter=content>...</parameter> </function> EndActions
        [TOOL_RESULT]{"output": "..."}[END_TOOL_RESULT]
    (era questo che veniva pronunciato: "le istruzioni/parametri per Hermes");
  - formattazione markdown: **grassetto**, *corsivo*, `code`, # titoli, elenchi,
    citazioni, link [testo](url), blocchi ```code```.

`sanitize_for_tts()` pulisce un testo completo. `TtsTextFilter` fa lo stesso in
STREAMING: accumula i chunk (spesso sub-parola), sopprime i blocchi suddetti
(anche a cavallo di piu' chunk) ed emette SOLO frasi complete e ripulite -> il TTS
riceve frasi intere, non frammenti.
"""
from __future__ import annotations

import re

# --- blocchi da NON pronunciare (rimozione del blocco COMPLETO) -------------
_COMPLETE_BLOCKS = [
    re.compile(r"<\s*(think|thought|reasoning|scratchpad|analysis|reflection)\s*>.*?"
               r"<\s*/\s*\1\s*>", re.I | re.S),
    re.compile(r"AssistantAction\b.*?\bEndActions\b", re.S),
    re.compile(r"\[\s*TOOL_RESULT\s*\].*?\[\s*END_TOOL_RESULT\s*\]", re.I | re.S),
    re.compile(r"<function\b[^>]*>.*?</\s*function\s*>", re.I | re.S),
    re.compile(r"<parameter\b[^>]*>.*?</\s*parameter\s*>", re.I | re.S),
]

# Marcatore di APERTURA di un blocco: se presente senza chiusura, si trattiene
# tutto da lì in poi (lo si emette solo quando il blocco si chiude e sparisce).
_OPEN_MARKER = re.compile(
    r"(<\s*(?:think|thought|reasoning|scratchpad|analysis|reflection)\s*>"
    r"|AssistantAction\b|\[\s*TOOL_RESULT\s*\]|<function\b|<parameter\b)", re.I)

# Tag/marcatori residui (chiusure orfane, ecc.) da cancellare comunque.
_STRAY = re.compile(
    r"</?\s*(?:function|parameter)\b[^>]*>|\bAssistantAction\b|\bEndActions\b"
    r"|\[\s*/?\s*(?:END_)?TOOL_RESULT\s*\]", re.I)

# Marcatori di sistema fra parentesi quadre in MAIUSCOLO (framing del prompt che
# il modello a volte rilegge): [OUT-OF-BAND USER MESSAGE], [SYSTEM], [CONTEXT]...
_SYS_MARKER = re.compile(r"\[\s*[A-Z][A-Z0-9 _/\-]{3,}\s*\]")

# Emoji e simboli pittografici: il TTS li VERBALIZZA ("faccina sorridente",
# "segno di spunta"...) quindi vanno rimossi prima della sintesi. Copre i
# blocchi emoji/simboli, frecce, dingbat, variation selector e ZWJ.
_EMOJI = re.compile(
    "["
    "\U0001F000-\U0001FBFF"   # emoji, simboli, bandiere, skin tone
    "←-⇿"           # frecce
    "⌀-⏿"           # simboli tecnici (orologi ecc.)
    "☀-➿"           # simboli vari + dingbat (stelle, spunte, mani)
    "⬀-⯿"           # frecce e simboli supplementari
    "⁉‼™ℹ"
    "︎️"            # variation selector
    "‍"                  # zero-width joiner
    "]+"
)

# Faccine TESTUALI isolate (:-) ;) :D ...): rimosse solo se circondate da
# spazi/inizio/fine riga, per non toccare punteggiatura legittima.
_TEXT_EMOTICON = re.compile(
    r"(?:(?<=\s)|^)[:;=8][-'^]?[)(\]\[DPpOo|/\\*]{1,2}(?=\s|$)", re.M)

# Frasi-istruzione isolate che il modello rilegge invece di eseguirle.
_INSTRUCTION_ECHO = re.compile(
    r"^(answer briefly|answer concisely|be (brief|concise)|keep it (brief|short)"
    r"|respond briefly|rispondi (in modo )?brev\w+|sii brev\w+)[.!]?$", re.I)

_SENT_END = re.compile(r"[.!?…：:;\n]")


def _strip_blocks(text: str) -> str:
    """Rimuove i blocchi completi (think / azioni / tool) in modo iterativo."""
    prev = None
    while prev != text:
        prev = text
        for rx in _COMPLETE_BLOCKS:
            text = rx.sub(" ", text)
    return text


def sanitize_for_tts(text: str) -> str:
    """Ripulisce un testo completo: via reasoning, tool-call e markdown."""
    if not text:
        return ""
    t = _strip_blocks(text)
    t = _STRAY.sub(" ", t)
    t = _SYS_MARKER.sub(" ", t)        # [OUT-OF-BAND USER MESSAGE] & simili
    t = _EMOJI.sub(" ", t)             # emoji/simboli: il TTS li leggerebbe
    t = _TEXT_EMOTICON.sub(" ", t)     # faccine testuali :-) ;) :D
    # blocchi e inline di codice
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    # link/immagini markdown -> solo il testo
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)
    # enfasi
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t)
    t = re.sub(r"\*([^*]+)\*", r"\1", t)
    t = re.sub(r"___([^_]+)___", r"\1", t)
    t = re.sub(r"__([^_]+)__", r"\1", t)
    t = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"\1", t)
    # pulizia per riga: titoli, citazioni, elenchi, righe orizzontali
    out_lines = []
    for ln in t.split("\n"):
        ln = re.sub(r"^\s{0,3}#{1,6}\s*", "", ln)
        ln = re.sub(r"^\s*>\s?", "", ln)
        ln = re.sub(r"^\s*[-*+]\s+", "", ln)
        ln = re.sub(r"^\s*\d+[.)]\s+", "", ln)
        if re.match(r"^\s*[-*_=]{3,}\s*$", ln):
            ln = ""
        out_lines.append(ln)
    t = "\n".join(out_lines)
    # simboli residui di formattazione
    t = t.replace("**", "").replace("*", "").replace("`", "").replace("#", "")
    t = re.sub(r"(?<!\w)[-–—_]{2,}(?!\w)", " ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r" +([.,!?;:])", r"\1", t)   # niente spazio orfano prima della punteggiatura
    t = re.sub(r" *\n *", "\n", t)
    t = re.sub(r"\n{2,}", "\n", t)
    t = t.strip()
    # Scarta una frase che e' SOLO un'istruzione di sistema riletta dal modello.
    if _INSTRUCTION_ECHO.match(t):
        return ""
    return t


class TtsTextFilter:
    """Filtro a streaming: chunk di testo -> frasi pulite pronte per il TTS."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, chunk: str) -> list[str]:
        """Aggiunge un chunk; ritorna le frasi complete e ripulite emergenti."""
        if chunk:
            self._buf += chunk
        return self._drain(final=False)

    def flush(self) -> list[str]:
        """Fine risposta: emette il residuo ripulito (scartando blocchi aperti)."""
        return self._drain(final=True)

    def _drain(self, final: bool) -> list[str]:
        # 1) togli i blocchi COMPLETI (think / azioni / tool)
        self._buf = _strip_blocks(self._buf)
        # 2) se c'e' un blocco APERTO non ancora chiuso, trattieni da lì in poi
        m = _OPEN_MARKER.search(self._buf)
        safe = self._buf if m is None else self._buf[: m.start()]
        held = "" if m is None else self._buf[m.start():]

        sentences: list[str] = []
        if final:
            s = sanitize_for_tts(safe)
            if s:
                sentences.append(s)
            self._buf = ""
            return sentences

        # 3) emetti solo FRASI complete dalla parte "sicura"
        last = 0
        for mm in _SENT_END.finditer(safe):
            seg = safe[last: mm.end()]
            last = mm.end()
            s = sanitize_for_tts(seg)
            if s:
                sentences.append(s)
        self._buf = safe[last:] + held
        return sentences
