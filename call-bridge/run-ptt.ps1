# Supervisore del push-to-talk callAPIcall.
# Riavvia `main.py ptt` all'infinito (auto-restart su crash/uscita).
# DEVE girare nella SESSIONE UTENTE (non come servizio sessione 0): il PTT usa
# hotkey globali, device audio e l'overlay tkinter, che un servizio non ha.
# Lanciato all'accesso dalla chiave Run HKCU "callAPIcall-PTT", finestra nascosta.

$ErrorActionPreference = 'Continue'
$dir  = 'C:\Projects\callAPIcall\call-bridge'
$py   = 'C:\Users\atain\AppData\Local\Programs\Python\Python310\python.exe'
$life = Join-Path $dir 'ptt-supervisor.log'
$out  = Join-Path $dir 'ptt.out'
$err  = Join-Path $dir 'ptt.log'

while ($true) {
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -Path $life -Value "[$ts] avvio PTT (main.py ptt)"
    try {
        $p = Start-Process -FilePath $py `
            -ArgumentList 'main.py', 'ptt' `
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
