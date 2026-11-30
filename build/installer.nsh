; Included by electron-builder (nsis.include). Puts resources\tools (ce.cmd) on the USER PATH, and takes it off again
; on uninstall (a failure is shown in the install log, never fatal; an update runs the old uninstaller first, so the entry is simply re-added). Per-user only (HKCU).
!macro customInstall
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\resources\tools\user-path.ps1" -Action add -Dir "$INSTDIR\resources\tools"`
  Pop $0
  StrCmp $0 "0" +2
    DetailPrint "Could not update the user PATH for the ce tool (user-path.ps1 exit code $0)."
!macroend

!macro customUnInstall
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\resources\tools\user-path.ps1" -Action remove -Dir "$INSTDIR\resources\tools"`
  Pop $0
  StrCmp $0 "0" +2
    DetailPrint "Could not update the user PATH for the ce tool (user-path.ps1 exit code $0)."
!macroend
