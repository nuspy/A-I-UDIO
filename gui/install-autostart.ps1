# Registra il supervisore del Control Center all'accesso (chiave Run HKCU,
# come "callAPIcall-PTT") e lo avvia subito. Eseguire una volta sola:
#   powershell -ExecutionPolicy Bypass -File install-autostart.ps1
# Per rimuovere l'autostart:
#   Remove-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'callAPIcall-ControlCenter'

$script = 'C:\Projects\callAPIcall\gui\run-control-center.ps1'
$cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""

Set-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' `
    -Name 'callAPIcall-ControlCenter' -Value $cmd
Write-Host "Autostart registrato (HKCU Run 'callAPIcall-ControlCenter')."

# Avvio immediato del supervisore (nascosto), se non gia' attivo.
Start-Process powershell.exe -ArgumentList @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', $script
) -WindowStyle Hidden
Write-Host "Supervisore avviato."
