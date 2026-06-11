"""Configurazione del call-bridge.

I valori si possono sovrascrivere con un file JSON (`config.json` accanto a
`main.py`) o con variabili d'ambiente `CALLBRIDGE_*`.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict, fields
from pathlib import Path


@dataclass
class Config:
    # --- App Android di controllo ---
    phone_host: str = "192.168.1.50"       # IP del telefono sulla LAN
    phone_port: int = 8080
    # Deve combaciare con ControlService.AUTH_TOKEN lato Android.
    auth_token: str = "change-me-shared-token"

    # --- Audio HFP (endpoint Bluetooth del telefono su Windows) ---
    # None = autodetect (cerca "Hands-Free HF Audio" del telefono target).
    hfp_input_device: int | None = None    # downlink: voce dell'interlocutore
    hfp_output_device: int | None = None   # uplink: voce sintetizzata da iniettare
    sample_rate: int = 16000               # 16k (mSBC wideband); fallback 8k
    block_ms: int = 100                    # dimensione blocco audio

    # --- Handy esteso (motore STT/TTS, su host Windows) ---
    handy_host: str = "127.0.0.1"
    handy_port: int = 8720                 # porta API di Handy (HANDY_API_PORT)

    # --- Server di controllo dell'orchestrator ---
    # L'orchestrator e' SERVER per i comandi da Hermes e per le chiamate in uscita.
    control_host: str = "127.0.0.1"
    control_port: int = 8770
    control_auth_token: str = "change-me-control-token"

    # --- Default di chiamata ---
    default_voice: str = "if_sara"
    default_lang: str = "it"
    default_stt_model: str | None = None   # None = usa il modello di default di Handy

    # --- Push-to-talk utente (Task #12) ---
    # Registra la hotkey globale nell'orchestrator. Lascia False se la
    # combinazione e' gia' posseduta da un altro programma (es. Handy ha gia'
    # registrato Ctrl+Space): evita il conflitto di registrazione.
    push_to_talk_enabled: bool = True
    # Hotkey half-duplex: durante il TTS il microfono viene ignorato (no eco
    # con le casse). Hotkey full-duplex: ascolta sempre (ideale con le cuffie).
    push_to_talk_hotkey: str = "shift+f1"            # agente completo, casse (half-duplex)
    push_to_talk_hotkey_fullduplex: str = "shift+f2"  # agente completo, cuffie (full-duplex)
    push_to_talk_hotkey_limited: str = "shift+f3"     # modello limitato (simulazione chiamate)
    # Pausa di silenzio (s) che chiude il turno parlato in half-duplex: gli
    # spezzoni STT separati da meno di tanto vengono uniti in un solo enunciato.
    ptt_turn_pause_s: float = 1.5
    # Pausa post-TTS (s): dopo che il TTS ha finito di parlare, il microfono
    # resta MUTO per questo tempo. Aspetta che l'eco del TTS si spenga
    # completamente dalle casse prima di riattivare il mic.
    ptt_post_tts_pause_s: float = 1.0
    # Warmup di ascolto (s): dopo la pausa post-TTS, il microfono viene
    # riattivato (audio va allo STT) ma il brain SCARTA gli enunciati per
    # questo tempo. Serve a: 1) far calibrare lo STT sul rumore di fondo
    # reale 2) catturare eventuali residui di eco 3) evitare falsi trigger.
    # Il primo enunciato valido viene accettato solo dopo questo periodo.
    ptt_listen_warmup_s: float = 0.8
    # Device audio per il push-to-talk: None = device di default dell'OS.
    ptt_input_device: int | None = None
    ptt_output_device: int | None = None

    # --- Copilota da conversazione (Task #22) ---
    # Hotkey Shift+F4: apre una finestra che ascolta l'INTERLOCUTORE di una
    # call/riunione SUL PC (cattura il loopback = audio in uscita del PC) e
    # suggerisce contesto + risposte. La voce dell'utente (microfono) NON viene
    # mai catturata, quindi non innesca risposte. Niente TTS (output solo testo).
    copilot_enabled: bool = True
    push_to_talk_hotkey_copilot: str = "shift+f4"
    # True = usa l'agente completo ACP (con tool/ricerche) anche per il copilota
    # (istanza dedicata, avviata alla prima attivazione). False = modello HTTP/stub.
    copilot_use_acp: bool = True
    copilot_loopback_samplerate: int = 48000  # sample rate del device di uscita
    copilot_lang: str = "it"
    copilot_num_responses: int = 3            # n. di risposte suggerite (regolabile in GUI)
    # Rispondi con audio: sintetizza (Handy TTS) la risposta scelta e la riproduce
    # sul device scelto. Per parlare DENTRO la call serve un cavo audio virtuale
    # (es. VB-CABLE) impostato come microfono dell'app di chiamata.
    copilot_audio_reply: bool = False         # default off (attivabile da checkbox)
    copilot_tts_output_device: int | None = None  # None = device di default dell'OS
    copilot_font_size: int = 22               # dimensione testo iniziale (regolabile)
    copilot_scroll_speed: float = 1.0         # autoscroll: frazione di vista/sec (0=off)
    # Nasconde la finestra dalla condivisione schermo / registrazione
    # (SetWindowDisplayAffinity WDA_EXCLUDEFROMCAPTURE, Win10 2004+): Zoom/Teams/
    # Meet/OBS non la catturano, ma resta visibile a te. Non protegge da una FOTO
    # dello schermo. Regolabile a runtime con il pulsante nella finestra.
    copilot_hide_from_capture: bool = True
    copilot_preamble: str = (
        "[Stai assistendo l'utente DURANTE una chiamata o riunione. Il testo qui "
        "sotto e' l'ultimo enunciato dell'INTERLOCUTORE (NON dell'utente): non "
        "rispondere come se fossi tu a parlare, ma aiuta l'utente a capire e a "
        "rispondere. Scrivi in italiano, conciso e leggibile a colpo d'occhio, in "
        "questo formato:\n"
        "CONTESTO: una riga che spiega cosa intende o chiede l'interlocutore.\n"
        "RISPOSTE: esattamente {n} risposte brevi che l'utente puo' dire, una per "
        "riga, ognuna su una riga che inizia con '- '.\n"
        "DATI: se servono fatti/numeri/ricerche, usa i tuoi strumenti e aggiungili "
        "qui appena disponibili; altrimenti ometti questa sezione. Non inventare. "
        "Non usare strumenti di sintesi vocale/TTS.]\n\n"
    )

    # --- Avatar video del copilota (worker MuseTalk) ---
    # L'avatar mostra una persona (foto/clip in avatar/persone/<nome>/) su una
    # webcam virtuale e ne sincronizza il labiale con le risposte TTS.
    # Si attiva dal copilota quando avatar_persona e' impostata.
    avatar_enabled: bool = False
    avatar_dir: str = "C:\\Projects\\callAPIcall\\avatar"
    avatar_persona: str = ""               # nome in avatar/persone/ ("" = disattivo)
    # Device audio su cui il worker riproduce la voce dell'avatar (None =
    # default OS; per parlare DENTRO la call: indice del cavo virtuale usato
    # come microfono dall'app di chiamata).
    avatar_audio_device: int | None = None
    # La PRIMA preparazione di un clip (landmark+latenti) richiede minuti.
    avatar_prepare_timeout_s: float = 600.0

    # --- Hermes ---
    # Hermes e' SERVER per le chiamate (vedi skill/SKILL.md per la spec).
    # L'orchestrator chiama: /incoming-call, /outgoing-call, /utterance (SSE),
    # /call-ended, /health su hermes_base_url.
    hermes_base_url: str = "http://127.0.0.1:8780"
    hermes_mode: str = "stub"              # "stub" = no-op locale | "http" = HermesClient

    # --- Agente Hermes COMPLETO via ACP (con tool/azioni) ---
    # Per la voce interna (F1/F2) e le chiamate vere: dialogo col full agent.
    # L'orchestrator lancia `hermes acp` in WSL e parla JSON-RPC su stdio.
    acp_enabled: bool = True
    acp_wsl_distro: str = "Ubuntu"
    # Comando eseguito in WSL (login shell). `--accept-hooks` auto-approva i
    # hook shell (autonomia). Aggiungere `-m MODEL --provider PROVIDER` se serve
    # forzare il modello/provider (es. LM Studio locale).
    acp_wsl_command: str = (
        "cd /home/ataini && exec /home/ataini/.hermes/hermes-agent/venv/bin/python "
        "-m hermes_cli.main acp --accept-hooks"
    )
    acp_cwd: str = "/home/ataini"          # cwd passato a session/new
    # Avvio di `hermes acp` lento (carica tool/MCP, anche server MCP che falliscono
    # in retry): timeout di init generoso.
    acp_init_timeout_s: float = 240.0
    acp_response_timeout_s: float = 300.0  # tetto attesa risposta (ricerche lunghe)
    # Istruzione iniettata nel prompt vocale: l'agente deve rispondere SOLO con
    # testo (l'audio lo genera l'orchestratore via Handy/Kokoro), niente tool TTS.
    # NB: un preamble "pesante" (regole tassative, "solo testo", ecc.) DISTURBA il
    # tool-calling dell'agente (gli fa emettere le chiamate-tool come testo non
    # eseguito). Tenerlo MINIMALE: i tool restano funzionanti come da tastiera e la
    # pulizia del parlato (markdown/markup/marcatori) la fa gia' il sanitizer TTS.
    acp_voice_preamble: str = (
        "[Conversazione a voce: rispondi in italiano, breve e naturale.]\n\n"
    )

    # --- Turn-taking / barge-in (Task #7) ---
    # Se l'interlocutore parla mentre il TTS sta suonando, la risposta in corso
    # viene interrotta. L'energia minima (RMS, audio float32) per considerare
    # l'audio "voce" e non eco residua del TTS.
    barge_in_enabled: bool = True
    barge_in_energy_threshold: float = 0.02

    # --- Voice gateway per l'app Android (Task #20) ---
    # WebSocket che riceve audio dall'app remota (via Tailscale/LAN), fa
    # STT -> Hermes -> TTS e rimanda testo+audio. Un turno per volta (viva voce)
    # o full-duplex (auricolare/bluetooth).
    gateway_enabled: bool = True
    gateway_host: str = "0.0.0.0"          # 0.0.0.0 per essere raggiungibile via Tailscale
    gateway_port: int = 8771
    gateway_auth_token: str = "change-me-control-token"  # token condiviso con l'app
    # Server HTTP per i media (immagini/video generati da Hermes): l'app li
    # scarica via URL (meglio del base64 sul WebSocket, soprattutto per i video).
    gateway_media_port: int = 8772

    # --- Modem GSM/GPRS USB (SIM800C su porta seriale, via CH340) ---
    # Chiamate cellulari dirette dal PC via comandi AT (alternativa al giro
    # Bluetooth-HFP). Su SIM800C l'audio e' solo a file/turn-based (CMEDPLAY/CREC);
    # lo stesso driver controlla anche i moduli 4G (EC25/SIM7600) che hanno audio
    # USB. Vedi callbridge/gsm_modem.py.
    # Selezione automatica del trasporto chiamate (callbridge/transport.py):
    #   "auto"    = rileva e sceglie (preferisce il chip GSM, fallback Android)
    #   "gsm"     = forza il modem SIM800C
    #   "android" = forza il telefono Android (HFP)
    #   "off"     = nessun routing automatico (comportamento legacy)
    call_transport: str = "auto"
    gsm_port: str = "COM6"                 # porta seriale del modem (CH340)
    gsm_baud: int = 115200
    # Conversazione turn-based a file (SIM800C): finestra di registrazione per
    # turno (niente VAD live -> finestra fissa), file su flash del modulo, volume
    # di riproduzione, attesa risposta dopo il dial. Da rifinire col test SIM.
    gsm_record_window_s: float = 8.0       # quanto registra l'interlocutore per turno
    gsm_answer_wait_s: float = 6.0         # attesa che l'altro risponda dopo ATD
    gsm_tts_file: str = "C:\\tts.amr"      # path (sulla flash del modulo) del TTS da riprodurre
    gsm_record_id: int = 1                 # id file per AT+CREC (1-99; file in C:\REC\<id>.DVI)
    gsm_play_volume: int = 80              # volume CMEDPLAY (0-100 circa)
    gsm_auto_answer: bool = True           # risponde da solo alle chiamate in arrivo

    # --- Controllo componenti dalla GUI (endpoint /components/*) ---
    # Eseguibile di Handy per start/stop/restart dal Control Center ("" = il
    # controllo di Handy e' disabilitato).
    handy_exe_path: str = ""
    # Comandi (eseguiti in `wsl -d acp_wsl_distro -- bash -lc ...`) per avviare/
    # fermare il servizio Hermes ("" = controllo disabilitato, solo monitoraggio).
    hermes_start_cmd: str = ""
    hermes_stop_cmd: str = ""

    # --- Comportamento ---
    poll_status_interval_s: float = 1.0    # frequenza polling /status del telefono
    tts_speed: float = 1.2                 # velocita' di sintesi TTS (1.0 = normale, >1 = piu' veloce)

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> "Config":
        cfg = cls()
        # 1) file JSON
        json_path = Path(path) if path else Path(__file__).resolve().parents[1] / "config.json"
        if json_path.exists():
            data = json.loads(json_path.read_text(encoding="utf-8"))
            for f in fields(cls):
                if f.name in data:
                    setattr(cfg, f.name, data[f.name])
        # 2) variabili d'ambiente (priorita' massima)
        for f in fields(cls):
            env = os.environ.get(f"CALLBRIDGE_{f.name.upper()}")
            if env is not None:
                current = getattr(cfg, f.name)
                if isinstance(current, bool):
                    setattr(cfg, f.name, env.lower() in ("1", "true", "yes"))
                elif isinstance(current, int) or (current is None and f.name.endswith("device")):
                    setattr(cfg, f.name, int(env))
                elif isinstance(current, float):
                    setattr(cfg, f.name, float(env))
                else:
                    setattr(cfg, f.name, env)
        return cfg

    def base_url(self) -> str:
        return f"http://{self.phone_host}:{self.phone_port}"

    def handy_base_url(self) -> str:
        return f"http://{self.handy_host}:{self.handy_port}"

    def handy_stt_url(self) -> str:
        return f"ws://{self.handy_host}:{self.handy_port}/stt/stream"

    def handy_tts_url(self) -> str:
        return f"ws://{self.handy_host}:{self.handy_port}/tts/stream"

    def as_dict(self) -> dict:
        return asdict(self)

    def save(self, path: str | os.PathLike[str] | None = None) -> None:
        """Scrive la configurazione corrente su file JSON."""
        json_path = Path(path) if path else Path(__file__).resolve().parents[1] / "config.json"
        json_path.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")
