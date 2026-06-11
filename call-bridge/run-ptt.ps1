# Supervisore dell'istanza unica callAPIcall.
# Riavvia `main.py all` all'infinito (auto-restart su crash/uscita): control
# server (chiamate) + voice gateway (app Android) + push-to-talk, nello stesso
# processo. DEVE girare nella SESSIONE UTENTE (non come servizio sessione 0): il
# PTT usa hotkey globali, device audio e l'overlay tkinter, che un servizio non
# ha. Lanciato all'accesso dalla chiave Run HKCU "callAPIcall-PTT", finestra nascosta.

$ErrorActionPreference = 'Continue'
$dir  = 'C:\Projects\callAPIcall\call-bridge'
$py   = 'C:\Users\atain\AppData\Local\Programs\Python\Python310\python.exe'
$life = Join-Path $dir 'ptt-supervisor.log'
$out  = Join-Path $dir 'ptt.out'
$err  = Join-Path $dir 'ptt.log'

while ($true) {
    # Sentinella di stop (scritta da POST /components/main/stop nella GUI):
    # finche' esiste NON rilanciamo. Lo start dalla GUI cancella il file.
    if (Test-Path (Join-Path $dir 'ptt.stop')) {
        Start-Sleep -Seconds 3
        continue
    }
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    # Pulizia orfani: se un precedente supervisore e' stato ucciso, il suo
    # `main.py all` figlio puo' essere sopravvissuto (Windows non uccide i figli)
    # e terrebbe occupate le porte 8770-8772. Lo termino prima di rilanciare,
    # cosi' il restart (anche via Task Scheduler) parte sempre pulito.
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'main\.py\s+all' } |
        ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }
    Add-Content -Path $life -Value "[$ts] avvio istanza unica (main.py all)"
    try {
        $p = Start-Process -FilePath $py `
            -ArgumentList 'main.py', 'all' `
            -WorkingDirectory $dir `
            -WindowStyle Hidden `
            -RedirectStandardOutput $out `
            -RedirectStandardError $err `
            -PassThru -Wait
        $code = $p.ExitCode
    } catch {
        $code = "errore avvio: $_"
    }
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -Path $life -Value "[$ts] PTT terminato (exit $code) -> riavvio tra 3s"
    Start-Sleep -Seconds 3
}
