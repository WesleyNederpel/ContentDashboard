# Restarts the app started by the StreamEndCredits task (for example after an update).
# Ending the task in Task Scheduler only kills the conhost.exe it launched: the supervisor and the app
# keep running as orphans, and a new run then waits for the busy port. So stop them directly.
$ErrorActionPreference = 'Stop'

$taskName = 'StreamEndCredits'
$port = 4790
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$supervise = Join-Path $repo 'scripts\supervise.ts'

# The supervisor first, so it cannot start a new app while the old one stops.
$supervisors = Get-CimInstance Win32_Process -Filter "Name='node.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine.Contains($supervise) }
foreach ($p in $supervisors) { Stop-Process -Id $p.ProcessId -Force }

$apps = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique |
    Where-Object { (Get-Process -Id $_ -ErrorAction SilentlyContinue).ProcessName -eq 'node' }
foreach ($id in $apps) { Stop-Process -Id $id -Force }

Write-Host "Gestopt: $(@($supervisors).Count) supervisor(s), $(@($apps).Count) app(s)."

Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
Start-ScheduledTask -TaskName $taskName

$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $deadline) {
    try {
        Invoke-RestMethod "http://127.0.0.1:$port/api/status" -TimeoutSec 2 | Out-Null
        Write-Host "App draait weer op http://127.0.0.1:$port"
        exit 0
    } catch {
        Start-Sleep -Milliseconds 500
    }
}
Write-Host "App reageert na 30 s nog niet op poort $port; kijk in de logs."
exit 1
