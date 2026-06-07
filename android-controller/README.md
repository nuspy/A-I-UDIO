# Call API Controller — app Android di controllo chiamate

App Android che fa da telecomando per le chiamate cellulari del telefono
gateway. Espone una piccola REST API sulla LAN; il call-bridge sul PC la usa
per comporre/rispondere/riagganciare e per leggere lo stato della chiamata.

**Non tocca mai l'audio.** L'audio della chiamata viaggia separatamente via
Bluetooth HFP verso il PC. Questa app si occupa solo del *controllo*.

## App telefono predefinita (dialer)

L'app si registra come **dialer predefinito** tramite un `InCallService`.
Questo le da' accesso pieno e affidabile a:
- stato per-chiamata (RINGING / DIALING / OFFHOOK / IDLE)
- **numero dell'interlocutore** (serve all'orchestrator per la logica
  "prefisso internazionale → lingua" sulle chiamate in arrivo)
- risposta/riaggancio tramite gli oggetti `Call`

Non viene mostrata alcuna UI di chiamata: il telefono e' un gateway headless.

## Requisiti

- Telefono Android **stock, non rooted** (target: Samsung S25 Ultra)
- Android 10+ (`minSdk = 29`)
- Per compilare: **Android Studio** (consigliato) oppure Gradle + Android SDK

## Build

### Con Android Studio
1. `File > Open` → seleziona la cartella `android-controller/`
2. Android Studio genera il Gradle wrapper e scarica le dipendenze
3. `Run`, oppure `Build > Build APK(s)`

### Da riga di comando
```
cd android-controller
gradle wrapper            # richiede Gradle installato (una tantum)
./gradlew assembleDebug   # -> app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

## Uso

1. Apri l'app sul telefono
2. **Concedi permessi** (telefono, stato chiamata, notifiche)
3. **Imposta come telefono predefinito** → conferma la richiesta di sistema
4. **Avvia servizio** → parte il Foreground Service col server HTTP
5. La schermata mostra l'indirizzo `http://<ip-telefono>:8080` e se l'app
   e' il dialer predefinito

## REST API

Auth: header `Authorization: Bearer <token>` — il token e' in
`ControlService.AUTH_TOKEN` (**da cambiare** prima dell'uso reale).

| Metodo | Endpoint  | Body                      | Descrizione                      |
|--------|-----------|---------------------------|----------------------------------|
| GET    | `/health` | —                         | `{"status":"ok"}`                |
| GET    | `/status` | —                         | stato chiamata corrente          |
| POST   | `/call`   | `{"number":"+39..."}`     | avvia una chiamata cellulare     |
| POST   | `/answer` | —                         | risponde alla chiamata in arrivo |
| POST   | `/hangup` | —                         | termina la chiamata corrente     |

`/status` ritorna:
```json
{
  "state": "IDLE|RINGING|DIALING|OFFHOOK",
  "number": "+39333...",        // numero dell'interlocutore
  "direction": "INCOMING|OUTGOING|",
  "since": 1700000000000
}
```

## Struttura

| File | Ruolo |
|------|-------|
| `CallControllerInCallService.kt` | `InCallService`: riceve le chiamate dal sistema |
| `CallRegistry.kt` | stato condiviso della chiamata + answer/hangup |
| `CallController.kt` | avvio chiamate in uscita (`TelecomManager.placeCall`) |
| `HttpServer.kt` | REST API (NanoHTTPD) |
| `ControlService.kt` | Foreground Service che ospita il server HTTP |
| `MainActivity.kt` | UI minima: permessi, ruolo dialer, avvio servizio |

`CallStateTracker.kt` e' stato superseduto (vedi il file) — rimuovibile a mano.

## Note tecniche

- Chiamata in uscita: `TelecomManager.placeCall`; una volta avviata, anche
  questa arriva all'InCallService.
- Risposta/riaggancio: `Call.answer()` / `Call.disconnect()` via `CallRegistry`.
- Per essere eleggibile come dialer: `MainActivity` ha gli intent-filter
  `DIAL` e l'`InCallService` ha `IN_CALL_SERVICE_UI=true` + permesso
  `BIND_INCALL_SERVICE`. Il ruolo si richiede a runtime con `RoleManager`.

## Limiti noti / TODO

- Token di auth hardcoded → spostare in schermata di configurazione
- HTTP in chiaro sulla LAN → ok in rete fidata; valutare TLS
- Nessun avvio automatico al boot → valutare un `BOOT_COMPLETED` receiver
