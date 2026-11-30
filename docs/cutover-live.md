# Cut-over: old live engine to the Stream App

Do this between streams, never while live. Both engines use port 4790 and the same data folder
(`%APPDATA%\stream-end-credits`), so only one may run at a time.

1. **Check that no stream is live.** Twitch is offline, and this shows `session` as `null`:
   ```powershell
   (Invoke-RestMethod http://127.0.0.1:4790/api/status).session
   ```

2. **Stop the old engine.** `scripts\uninstall-autostart.ps1` only removes the `StreamEndCredits` scheduled task
   (no autostart at the next logon). It does not stop what is running, so stop that too (the same stop as the first
   half of `restart-autostart.ps1`):
   ```powershell
   cd C:\Users\wesle\Documents\stream-end-credits
   $supervise = Join-Path (Get-Location) 'scripts\supervise.ts'
   Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($supervise) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
   Get-NetTCPConnection -LocalPort 4790 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | Where-Object { (Get-Process -Id $_ -ErrorAction SilentlyContinue).ProcessName -eq 'node' } | ForEach-Object { Stop-Process -Id $_ -Force }
   .\scripts\uninstall-autostart.ps1
   ```
   Stop the supervisor first, otherwise it restarts the engine. Port 4790 must now be free.

3. **Install the new release**, or let the installed app update itself, then start the app (it also starts at logon).
   The app starts the live engine by itself.

4. **Check once** that the new engine took over:
   ```powershell
   Invoke-RestMethod http://127.0.0.1:4790/api/status
   ```
   Expect `twitch` = `connected`, and the app's Home screen shows the Live engine as **Running**.
   The Live screen shows the panel.

5. **Test the credits in OBS.** In the panel open the `Testen` tab and start the test credits; the OBS scene
   `Ending` should play them.

6. **Rollback** (anything wrong): quit the app from the tray icon (Quit), then:
   ```powershell
   cd C:\Users\wesle\Documents\stream-end-credits
   .\scripts\install-autostart.ps1
   .\scripts\restart-autostart.ps1
   ```
   Both engines use the same data folder, so no data is lost going back.

7. **Known:**
   - The installed app and a dev `npm start` share the single-instance lock, and the old engine holds 4790, so never run
     them together. Quit the installed app before developing.
   - YouTube may need a new login after the switch: open `http://127.0.0.1:4790/auth/youtube`.
