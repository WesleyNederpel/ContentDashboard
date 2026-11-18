# Removes the StreamEndCredits scheduled task if it exists.
$ErrorActionPreference = 'Stop'
$taskName = 'StreamEndCredits'
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "Taak '$taskName' verwijderd."
} else {
    Write-Host "Taak '$taskName' bestond niet."
}
