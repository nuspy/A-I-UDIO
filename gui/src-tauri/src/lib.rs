//! Control Center — comandi Tauri locali.
//!
//! Coprono cio' che il control server NON puo' fare quando e' giu':
//! leggere il config (token di auth), verificare le porte, ripartire il
//! supervisore run-ptt. Il resto passa tutto dall'HTTP del backend.

use std::net::TcpStream;
use std::path::PathBuf;
use std::time::Duration;

/// Radice del backend call-bridge (installazione su questa macchina).
const BRIDGE_DIR: &str = r"C:\Projects\callAPIcall\call-bridge";

fn bridge_path(name: &str) -> PathBuf {
    PathBuf::from(BRIDGE_DIR).join(name)
}

/// Contenuto di call-bridge/config.json (per host/porta/token del bridge).
#[tauri::command]
fn read_bridge_config() -> Result<String, String> {
    std::fs::read_to_string(bridge_path("config.json"))
        .map_err(|e| format!("config.json non leggibile: {e}"))
}

/// True se qualcosa ascolta su 127.0.0.1:port (probe di raggiungibilita').
#[tauri::command]
fn is_port_open(port: u16) -> bool {
    TcpStream::connect_timeout(
        &([127, 0, 0, 1], port).into(),
        Duration::from_millis(1200),
    )
    .is_ok()
}

/// Rimuove la sentinella ptt.stop (il supervisore riprende a rilanciare).
#[tauri::command]
fn clear_stop_sentinel() -> Result<bool, String> {
    let sentinel = bridge_path("ptt.stop");
    if sentinel.exists() {
        std::fs::remove_file(&sentinel).map_err(|e| e.to_string())?;
        return Ok(true);
    }
    Ok(false)
}

/// Avvia il supervisore run-ptt.ps1 (finestra nascosta). Da usare SOLO quando
/// il main e' giu' e il supervisore non sta gia' girando: il chiamante (GUI)
/// prima cancella la sentinella e attende qualche secondo che la porta 8770
/// si apra da sola (supervisore gia' attivo che rilancia).
#[tauri::command]
fn start_supervisor() -> Result<String, String> {
    let script = bridge_path("run-ptt.ps1");
    if !script.is_file() {
        return Err(format!("script non trovato: {}", script.display()));
    }
    std::process::Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
        ])
        .arg(&script)
        .spawn()
        .map_err(|e| format!("avvio supervisore fallito: {e}"))?;
    Ok("supervisore avviato".into())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            read_bridge_config,
            is_port_open,
            clear_stop_sentinel,
            start_supervisor,
        ])
        .run(tauri::generate_context!())
        .expect("errore nell'avvio dell'applicazione Tauri");
}
