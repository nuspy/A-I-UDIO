# callAPIcall

Agente telefonico AI: **Hermes** conduce in autonomia una chiamata cellulare
reale. La voce dell'interlocutore viene trascritta (STT), passata a Hermes, e
la sua risposta viene riprodotta nella chiamata via TTS.

## Come funziona (in breve)

Il telefono Android stock **non puo'** dare accesso all'audio della chiamata a
un'app senza root. La soluzione non e' "bypassare" il blocco ma **aggirarlo**:
l'audio della chiamata esce dal telefono via **Bluetooth HFP** verso il PC, che
Windows tratta come un auricolare vivavoce. Il telefono riceve solo *comandi*
(componi/rispondi/riaggancia); l'audio lo gestisce il PC.

```
RICEVENTE ──cellulare── TELEFONO Android        [solo controllo chiamata]
                            │ Bluetooth HFP
              ┌─────────────▼──────────────────────────────┐
              │  PC Windows 11  (il "box")                 │
              │  • call-bridge: orchestratore + I/O audio  │
              │  • Handy esteso: STT continuo              │
              │  • TTS                                     │
              └─────────────┬──────────────────────────────┘
                            │ testo (localhost)
              ┌─────────────▼──────────────────────────────┐
              │  WSL Ubuntu — Hermes Agent (il cervello)   │
              └────────────────────────────────────────────┘
```

## Struttura del repo

| Cartella            | Cosa contiene                                              | Task |
|---------------------|------------------------------------------------------------|------|
| `poc/`              | Script di verifica: probe audio HFP, test API telefono     | #1   |
| `android-controller/` | App Android di controllo chiamate (Kotlin, Telecom API)  | #2   |
| `call-bridge/`      | Servizio Windows: orchestratore + I/O audio HFP            | #3   |
| (Handy esteso)      | STT continuo — `C:\Projects\Handy-API` esteso              | #4   |
| `call-bridge/` TTS  | Modulo TTS                                                 | #5   |
| (plugin Hermes)     | Integrazione con `~/.hermes/hermes-agent`                  | #6   |

## Stato

Tutto il codice e' scritto e verificato per quanto possibile senza l'hardware
(i moduli Python compilano e si cablano; Handy compila con `cargo check`).
Restano il **test reale** e l'integrazione di Hermes.

- [~] #1 PoC audio HFP — script pronto, **test reale da fare** (serve una chiamata)
- [~] #2 App Android — **codice completo** (dialer predefinito / InCallService); da compilare e installare
- [x] #3 Call-bridge — orchestratore a stream + server di controllo
- [x] #4 STT continuo — estensione Handy `/stt/stream` (compila)
- [x] #5 TTS Kokoro streaming — estensione Handy `/tts/stream` (compila)
- [x] #6 Integrazione Hermes — spec server-side in `skill/SKILL.md` + `hermes_server.py` di riferimento + `HermesClient`/`HermesSession` lato orchestrator
- [x] #7 Turn-taking + barge-in — energy gate anti-eco + interruzione del TTS
- [x] #8 Setup Kokoro — `setup/setup_kokoro.py`
- [x] #9 Handy: canale di controllo + lifecycle modelli (compila)
- [x] #10 Orchestrator: settings + API di controllo (server per comandi da Hermes)
- [x] #11 Orchestrator: chiamate in arrivo (prefisso→lingua, auto-accept, notifica Hermes)
- [x] #12 Orchestrator: push-to-talk (hotkey, I/O di default OS)
- [x] #13 Skill per agenti — `skill/` (SKILL.md + callctl.py)

### Per arrivare al funzionamento end-to-end
1. Test audio HFP reale (#1) — serve una chiamata
2. Build + install dell'app Android (#2) e impostarla come telefono predefinito
3. `setup/setup_kokoro.py` + build di Handy (vedi HANDY_EXTENSION.md)
4. Avviare il server agente (Hermes: implementa la spec di [skill/SKILL.md](skill/SKILL.md),
   o esegui `skill/hermes_server.py` come stub di prova) e mettere
   `hermes_mode: "http"` nel config del call-bridge
5. Tuning a runtime (soglia barge-in, latenze)

**Installazione end-to-end**: [INSTALL.md](INSTALL.md)

Altri documenti: [HANDY_EXTENSION.md](HANDY_EXTENSION.md) · [setup/README.md](setup/README.md) · [android-controller/README.md](android-controller/README.md) · [call-bridge/README.md](call-bridge/README.md) · [skill/SKILL.md](skill/SKILL.md)

### Decisioni architetturali fissate
- App Android = **dialer predefinito** (InCallService) per il caller ID affidabile
- **Ruoli client/server**: Hermes è server per le chiamate *in arrivo* (l'orchestrator lo notifica);
  l'orchestrator è server per le chiamate *in uscita* e i comandi che partono da Hermes
- STT/TTS in **streaming** ovunque possibile; Hermes inoltra il testo token-per-token

## Vincolo chiave

WSL2 non vede i device audio Bluetooth di Windows: audio + STT + TTS + controllo
telefono girano **sull'host Windows**; Hermes resta in WSL; comunicano via
localhost.
