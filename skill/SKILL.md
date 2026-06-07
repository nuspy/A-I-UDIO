---
name: phone-calls
description: Effettua e gestisce chiamate telefoniche cellulari reali tramite il gateway callAPIcall. Permette all'agente sia di INIZIARE chiamate in uscita (via callctl.py) sia di GESTIRE chiamate in arrivo (esponendo un piccolo server HTTP che l'orchestrator chiama). Usala quando l'utente vuole fare una telefonata, quando devi gestire una chiamata che arriva, gestire i modelli vocali, o conoscere lo stato delle chiamate.
---

# Phone Calls — gateway callAPIcall

Questa skill collega l'agente al gateway telefonico **callAPIcall**.

L'integrazione e' **bidirezionale**:

| Direzione | Chi inizia | Chi e' SERVER | Strumento |
|-----------|-----------|---------------|-----------|
| **Chiamate in uscita / comandi** | l'agente | l'orchestrator | `callctl.py` (in questa cartella) |
| **Chiamate in arrivo / conversazione** | l'orchestrator | **l'agente (tu!)** | il tuo HTTP server (vedi sotto) |

L'agente deve fare **due cose**:
1. Usare `callctl.py` quando vuole fare una chiamata o gestire i modelli (Parte 1).
2. **Esporre un piccolo server HTTP** (default porta 8780) per ricevere le notifiche di chiamata e generare le risposte durante la conversazione (Parte 2).

---

## Parte 1 — Comandi verso l'orchestrator (`callctl.py`)

Strumento da riga di comando per fare chiamate in uscita e gestire i modelli.

Config via env (con default sensati):
- `CALLBRIDGE_CONTROL_URL`  — default `http://127.0.0.1:8770`
- `CALLBRIDGE_CONTROL_TOKEN` — default `change-me-control-token`

| Comando | Cosa fa |
|---------|---------|
| `python callctl.py status` | stato orchestrator + telefono + modelli in VRAM |
| `python callctl.py models` | voci e lingue disponibili |
| `python callctl.py prepare [--stt-model M]` | carica i modelli in VRAM (pre-warm) |
| `python callctl.py call <numero> [--voice V] [--lang L]` | chiamata in uscita |
| `python callctl.py hangup` | termina la chiamata corrente |
| `python callctl.py unload [--component stt\|tts\|all]` | scarica i modelli dalla VRAM |

Codice di uscita `0` se l'operazione e' andata a buon fine, `1` altrimenti.
Output sempre JSON.

### Flusso tipico — chiamata in uscita

1. `python callctl.py models` per vedere le voci disponibili (es. `if_sara` it).
2. *(opzionale)* `python callctl.py prepare` per pre-caricare i modelli.
3. `python callctl.py call +39333xxxxxxx --voice if_sara --lang it`.
4. Da qui in poi sei nel server-side: l'orchestrator iniziera' a chiamarti
   sul tuo `/outgoing-call` e poi su `/utterance` (vedi Parte 2).
5. `python callctl.py hangup` per chiudere quando la conversazione finisce.

---

## Parte 2 — Il TUO server (l'agente come server delle chiamate)

L'orchestrator vede l'agente come un **server HTTP**. Quando arriva una
chiamata (o sta per partirne una in uscita), l'orchestrator notifica il tuo
server e, durante la conversazione, ti manda ogni enunciato trascritto
chiedendoti la risposta in streaming.

**Indirizzo atteso**: l'orchestrator chiama `hermes_base_url` (default
`http://127.0.0.1:8780`). Aggiorna il config dell'orchestrator se metti il
server su un'altra porta.

**Modalita'**: nel config dell'orchestrator imposta `hermes_mode: "http"`
perche' l'orchestrator usi il tuo server reale (altrimenti gira con uno stub
locale).

### Riferimento pronto: `hermes_server.py`

In questa cartella c'e' una **implementazione di riferimento** completa e
funzionante in Flask (~120 righe).

```bash
pip install flask
python hermes_server.py                   # bind 127.0.0.1:8780
python hermes_server.py --port 8781       # porta personalizzata
```

Funziona subito con uno stub che fa eco al testo. Per usare il tuo LLM
streaming: sostituisci `RESPOND_FN` con una tua funzione `respond(session_id,
text, direction) -> Iterator[str]`. Lo stub e' commentato per mostrare il pattern.

> **Per agenti complessi (es. Hermes)**: la spec qui sotto e' indipendente
> dal framework. Puoi implementare gli endpoint dentro il tuo runtime (per
> Hermes: come "platform adapter" nel gateway) oppure tenere `hermes_server.py`
> come processo separato che inoltra le chiamate al tuo LLM.

### Spec degli endpoint

Tutti gli endpoint accettano e rispondono JSON, tranne `/utterance` che
risponde **text/event-stream** (Server-Sent Events).

#### `GET /health`
```
Response  200  {"status": "ok"}
```
Liveness probe — l'orchestrator non lo usa attivamente, ma utile per il debug.

#### `POST /incoming-call`
Notifica che e' in corso di accettazione una chiamata in arrivo. L'orchestrator
ha gia' dedotto la **lingua** dal prefisso internazionale del chiamante.

```
Request body
{
  "session_id": "<opaco, generato dall'orchestrator>",
  "number":     "+39333...",
  "voice":      "if_sara",        // voce TTS scelta
  "lang":       "it"               // codice lingua (Kokoro)
}

Response  200  {"status": "ready"}
          503  {"error": "..."}     se non puoi accettare
```

**Cosa fare**:
- Apri una nuova sessione di conversazione associata a `session_id`.
- Memorizza `lang` e `voice`: ti serviranno per generare risposte coerenti.
- **Non emettere ancora nulla**: il primo `/utterance` arrivera' quando
  l'interlocutore parla.
- L'orchestrator gia' accetta la chiamata in autonomia: non rispondere
  "ready" se non puoi davvero gestirla — meglio un 503 (la chiamata e' gia'
  partita ma puoi rifiutare di rispondere).

#### `POST /outgoing-call`
Notifica simmetrica a `/incoming-call`, per le chiamate **in uscita** che hai
iniziato tu via `callctl.py call`. Stesso payload, stessa risposta.

**Cosa fare**: di solito sai gia' lo scopo della chiamata (sei stato tu a
deciderla). Apri la sessione e preparati a un'apertura proattiva — la prima
voce in scena potresti essere tu non appena l'altro risponde.

#### `POST /utterance`  *(streaming SSE)*
Il cuore della conversazione. L'orchestrator manda un enunciato trascritto;
tu **streami** la risposta come Server-Sent Events.

```
Request body
{
  "session_id": "<id ricevuto in incoming/outgoing-call>",
  "text":       "<cio' che ha detto l'interlocutore>",
  "direction":  "INCOMING" | "OUTGOING"
}

Response  Content-Type: text/event-stream

  data: {"chunk":"Buongiorno"}

  data: {"chunk":", "}

  data: {"chunk":"sono "}

  data: {"chunk":"Sara."}

  data: {"done":true}
```

**Cosa fare**:
- Esegui il tuo LLM in modalita' **streaming** (token-per-token).
- Per ogni chunk emesso dall'LLM, scrivi un evento `data: {"chunk":"..."}\n\n`
  sulla risposta e **flushala subito** (in Flask: usa un generatore).
- A fine generazione: `data: {"done":true}\n\n`, poi chiudi.
- In caso di errore: `data: {"error":"..."}\n\n` + `done:true`. L'orchestrator
  smettera' di leggere ma proseguira' la chiamata in silenzio.
- Aggiorna lo storico della conversazione con la coppia (user, assistant).

**Perche' lo streaming e' importante**: l'orchestrator inoltra ogni chunk
direttamente al motore TTS (Handy + Kokoro), che sintetizza per-frase. La
voce dell'agente **parte appena hai emesso la prima frase**, senza aspettare
la fine della risposta. La latenza percepita scende da "tutta la risposta"
a "primo confine di frase". Vale la pena.

**Limite di lunghezza**: nessuno imposto dal protocollo, ma sopra ~200
caratteri senza punteggiatura di fine frase il TTS sintetizza comunque (per
non far attendere troppo l'interlocutore). Usa frasi: aiutano TTS e l'altro.

**Lingua**: rispondi nella `lang` indicata in `/incoming-call`. La voce e'
gia' scelta lato TTS: produci solo il testo.

#### `POST /call-ended`
La chiamata e' terminata (l'interlocutore ha riagganciato o l'orchestrator ha
ricevuto `hangup`).

```
Request body  {"session_id": "<id>"}
Response 200  {"status": "ok"}
```

**Cosa fare**: chiudi la sessione, salva l'eventuale storico, libera risorse.

### Ciclo di vita di una sessione

```
Chiamata in ARRIVO:
  orchestrator ──POST /incoming-call──> agente   (ack "ready")
                                          │ ...l'orchestrator accetta la chiamata
  orchestrator ──POST /utterance──────> agente   (SSE: chunk... done)
                                          │ ...la voce dell'agente parla
  orchestrator ──POST /utterance──────> agente   (SSE: chunk... done)
                                          │ ...n giri di conversazione
  orchestrator ──POST /call-ended─────> agente   (cleanup)

Chiamata in USCITA:
  agente       ──callctl.py call────> orchestrator (compone + connette)
  orchestrator ──POST /outgoing-call─> agente     (ack "ready")
  orchestrator ──POST /utterance────> agente     (SSE: ...) - n giri
  orchestrator ──POST /call-ended───> agente     (cleanup)
```

### Buone pratiche

- **Multi-sessione**: piu' chiamate non possono coesistere allo stato attuale
  dell'orchestrator (gestisce una sessione per volta), ma il server agente
  dovrebbe comunque saper distinguere via `session_id` — ti rendera' la
  conversazione robusta anche a `/utterance` in arrivo con `session_id`
  sconosciuto (gestiscili in modo permissivo, vedi `hermes_server.py`).

- **Storico**: tieni lo storico per sessione (almeno gli ultimi N turni),
  cosi' la risposta a un `/utterance` puo' usare il contesto.

- **Persona / lingua**: il system prompt dell'LLM dovrebbe includere la
  lingua e un'identita' coerente ("Sei un agente telefonico, rispondi in
  italiano, breve e cortese."). La lingua arriva nel notify, non si re-invia.

- **Latenza**: emetti il primo chunk **il prima possibile**. Anche un saluto
  iniziale ("Buongiorno, ") prima della generazione vera abbatte la latenza
  percepita.

- **Bilateralita'**: se sei un agente complesso (Hermes), per la stessa
  sessione la conversazione e' una serie di turni — non pensare a `/utterance`
  come a richieste indipendenti.

---

## Installazione della skill

Copia o collega la cartella `skill/` come skill dell'agente:
- **Claude Code**: in `~/.claude/skills/phone-calls/`
- **Hermes**: nella cartella `skills/` di hermes-agent
  (oppure registra `hermes_server.py` come platform adapter del gateway)

Assicurati che l'orchestrator sia in esecuzione (`python main.py serve` nel
call-bridge) e che le env var `CALLBRIDGE_CONTROL_URL` /
`CALLBRIDGE_CONTROL_TOKEN` puntino ad esso. Se vuoi che l'orchestrator usi il
tuo server reale (e non lo stub), nel suo `config.json` imposta:

```json
{ "hermes_mode": "http", "hermes_base_url": "http://127.0.0.1:8780" }
```
