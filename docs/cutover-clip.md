# Cut-over: old ClipEditor dashboard to the Stream App

The old dashboard (OneDrive `ClipEditor\scripts\dashboard.py`) and the app's clip engine both serve port 8765 and use
the same data (the OneDrive `ClipEditor` folder, `%LOCALAPPDATA%\ClipEditor\temp`, `secrets.json`), so only one may
run at a time. Since 0e97a24 a second one refuses to start instead of sharing the port.
Run the PowerShell blocks in a normal PowerShell (not inside the Claude app: it virtualises `%LOCALAPPDATA%` writes).

Paths used below:
```powershell
$clip   = "$env:USERPROFILE\OneDrive\Obsidian Vault\ClipEditor"
$app    = "$env:LOCALAPPDATA\Programs\stream-app"
$ce     = "$app\resources\tools\ce.py"
$pyw    = (Get-Command pythonw.exe).Source          # the Python 3.12 pythonw (py -3.12 -c "import sys; print(sys.executable)")
```

1. **Update the app first, while the old dashboard still runs.** Publish the release and let the installed app update.
   Home shows the Clip engine as **Off: not configured**. That is harmless: nothing touches the old dashboard.

2. **Between streams, nothing running.** Check:
   - no stream is live: `(Invoke-RestMethod http://127.0.0.1:4790/api/status).session` is empty;
   - no clip work: the old dashboard's Activity shows no stream in intake/fetch, and Review shows no preview rendering
     (`(Invoke-RestMethod http://127.0.0.1:8765/api/jobs)` has no `queued`/`running` job).

3. **Stop the old dashboard and remove its autostart.** In the Claude sessions, stop both watchers first (editing
   session and Clip Poster session): they run from the OneDrive scripts.
   ```powershell
   Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -like "*ClipEditor\scripts\dashboard.py*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
   cd $clip
   python scripts\dashboard.py --uninstall      # Start-menu shortcut, login shortcut, both scheduled tasks
   ```

4. **Tell the app where the data is** (UTF-8 without BOM):
   ```powershell
   $settings = "$env:APPDATA\WesleyNederpel Stream App\settings.json"
   $json = @{ clipData = $clip } | ConvertTo-Json
   [IO.File]::WriteAllText($settings, $json, (New-Object Text.UTF8Encoding $false))
   ```
   If the file already exists with other keys, add `clipData` to it instead of overwriting.

5. **Quit the app from the tray and start it again.** Its clip engine then takes port 8765.

6. **Check.**
   - Home: the Clip engine card says **Running**.
   - `Invoke-RestMethod http://127.0.0.1:8765/api/engine` shows `engine: True` and a `code` path under `$app`.
   - `http://localhost:8765/` loads; Review shows the waiting previews.
   - Discord (when it is on): the dashboard's Settings → Discord says `connected`, and the channel gets no duplicate posts.
   - The engine log `%LOCALAPPDATA%\StreamApp\logs\clip-engine.log` has no traceback.

7. **Scheduled tasks again, now through the app's launcher** (`pythonw`: no console window):
   ```powershell
   schtasks /Create /F /SC HOURLY /TN "ClipEditor snapshot" /TR "`"$pyw`" `"$ce`" dashboard.py --snapshot"
   schtasks /Create /F /SC MINUTE /MO 15 /TN "ClipEditor post" /TR "`"$pyw`" `"$ce`" dashboard.py --post"
   schtasks /Run /TN "ClipEditor post"
   ```
   After a minute: `schtasks /Query /TN "ClipEditor post" /V /FO LIST` shows Last Result `0`, and
   `%LOCALAPPDATA%\StreamApp\logs\ce.log` has no new line.

8. **Start-menu shortcut that only opens the window** (no server of its own):
   ```powershell
   $edge = "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"
   $s = (New-Object -ComObject WScript.Shell).CreateShortcut("$env:APPDATA\Microsoft\Windows\Start Menu\Programs\ClipEditor.lnk")
   $s.TargetPath = $edge
   $s.Arguments = "--app=http://localhost:8765/ --user-data-dir=`"$env:LOCALAPPDATA\ClipEditor\edge`" --no-first-run"
   $s.IconLocation = "$app\resources\engines\clip\dashboard\icon.ico"
   $s.Save()
   ```

9. **Claude sessions.** `ClipEditor/CLAUDE.md` and `notes/pipeline.md` switch from `python scripts/X.py` to the app's
   launcher (Wesley's OK at that moment). From Git Bash:
   `python -u "$LOCALAPPDATA/Programs/stream-app/resources/tools/ce.py" X.py <args>`.
   Use `ce.py`, not `ce.cmd`, in sessions: it is one process (stopping it stops the script, even when only that process
   is killed), Git Bash finds it without the `.cmd` name, and the scheduled tasks use the same launcher. Restart both watchers with the new command; the dashboard then says **Claude active**.

10. **Live check.** One inbox clip goes plan → preview → Review → Approve through the app. While its preview renders,
    `Invoke-RestMethod http://127.0.0.1:8765/api/busy` says `busy: True`.

11. **Rollback** (anything wrong): quit the app from the tray (it frees 8765), then
    ```powershell
    Remove-Item "$env:APPDATA\WesleyNederpel Stream App\settings.json"    # or remove only clipData
    cd $clip
    python scripts\dashboard.py --install
    pythonw scripts\dashboard.py --background
    ```
    Switch Discord off and on once in the dashboard's Settings to re-create the login shortcut, put the old
    commands back in `CLAUDE.md`, and restart the watchers. Start the app again: its clip engine stays off
    without `clipData`, while the live engine keeps running.

12. **Known:**
    - The OneDrive `scripts/`, `dashboard/` and `tests/` stay until Wesley's OK (plan Task 9 step 4). The laptop has
      no app yet (phase 5), so until then a session there runs `python scripts/X.py` from the OneDrive folder.
    - `ce` in PowerShell is `ce.cmd` (on the user PATH after install), for people. A quoted `&` in an argument is not
      supported there.
    - Nothing in the app UI sets `clipData` yet (step 4 does it by hand).
