; Included by electron-builder (nsis.include). Puts resources\tools (ce.cmd) on the USER PATH, and takes it off again
; on uninstall (an update runs the old uninstaller first, so the entry is simply re-added). Per-user only (HKCU).
!macro customInstall
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\resources\tools\user-path.ps1" -Action add -Dir "$INSTDIR\resources\tools"`
  Pop $0
!macroend

!macro customUnInstall
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\resources\tools\user-path.ps1" -Action remove -Dir "$INSTDIR\resources\tools"`
  Pop $0
!macroend
