# Cut-over: old live engine to the Stream App

Both engines use port 4790 and the same data folder (`%APPDATA%\stream-end-credits`), so only one may run at a time.
OBS needs no changes: the new engine serves the same `127.0.0.1:4790` URLs.
If PowerShell blocks a script, run it as `powershell -ExecutionPolicy Bypass -File <script>`.

1. **Update the installed app first, while the old engine still runs.** Publish the new release and let the installed
   app update (or install it). Check the version at the bottom of the sidebar. Home shows the Live engine as
   "Port in use" (old autostart still running). That is harmless: the app does not touch the old engine.

2. **Between streams, with no stream live**, stop the old engine. `scripts\uninstall-autostart.ps1` only removes the
   `StreamEndCredits` scheduled task and does not stop what is running, so stop that too (the same stop as the first
   half of `restart-autostart.ps1`; the supervisor first, otherwise it restarts the engine):
   ```powershell
   (Invoke-RestMethod http://127.0.0.1:4790/api/status).session   # must be empty: no stream is live
   cd "$env:USERPROFILE\Documents\stream-end-credits"
   $supervise = Join-Path (Get-Location) 'scripts\supervise.ts'
   Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($supervise) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
   Get-NetTCPConnection -LocalPort 4790 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | Where-Object { (Get-Process -Id $_ -ErrorAction SilentlyContinue).ProcessName -eq 'node' } | ForEach-Object { Stop-Process -Id $_ -Force }
   .\scripts\uninstall-autostart.ps1
   ```
   Tip: quit the app from the tray before this step, so that its first start in step 3 takes the port.

3. **Quit the app from the tray and start it again.** The engine does not retry after "Port in use", so it needs a
   fresh start. Its engine then takes port 4790.

4. **Check.**
   - Home: the Live engine card says **Running**.
   - `Invoke-RestMethod http://127.0.0.1:4790/api/status` shows `twitch` = `connected`.
   - Once OBS is open, the panel's Overlay row shows OBS connected.

5. **Test the credits in OBS.** In the panel open the `Testen` tab and start the test credits; the OBS scene
   `Ending` should play them.

6. **Rollback** (anything wrong): quit the app from the tray (Quit), which frees the port. Then:
   ```powershell
   cd "$env:USERPROFILE\Documents\stream-end-credits"
   .\scripts\install-autostart.ps1
   .\scripts\restart-autostart.ps1
   ```
   Logins survive a rollback. Verified 2026-11-30: both engines use the same DPAPI-encrypted files in
   `%APPDATA%\stream-end-credits`, and after the app's engine had run, the old engine reconnected to Twitch with them.

7. **Known:**
   - The installed app and a dev `npm start` share the single-instance lock, and the old engine holds 4790: never run
     them together. Quit the installed app before developing.
   - YouTube may need a new login after the switch. Use the login button in the panel; it opens in your browser
     (or go to `http://127.0.0.1:4790/auth/youtube`).
   - An update waits while a stream is live (or while Twitch is down and OBS still shows the overlay).
