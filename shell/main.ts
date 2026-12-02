import { app, BrowserWindow, dialog, ipcMain, shell } from 'electron';
import electronUpdater from 'electron-updater';
import { existsSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { acquireSingleInstance } from './single-instance.ts';
import { createTray, type TrayHandle } from './tray.ts';
import { createUpdater, waitingText, type AutoUpdaterLike, type UpdateState, type Updater } from './updater.ts';
import type { IdleProbe } from './idle.ts';
import { startEngine, stopAll, STOP_ALL_MS, type EngineHandle, type EngineSpec, type EngineStatus } from './engines.ts';
import { liveEngineSpec, type AppPaths } from './live-engine.ts';
import { engineOwner, portOwner, type PortOwner } from './ports.ts';
import { clipProbe, liveProbe } from './probes.ts';
import { applyStreamsRole, retryStreamsOff, streamsOn } from './roles.ts';
import { clipCodeDir, clipEngineSpec, findPython, planClipEngine, CLIP_IDENTITY_URL, CLIP_PORT, REAL_EXEC } from './python.ts';
import { checkSetup, hasNvidia, isSetupId, whichOnPath, type SetupDeps } from './setup-check.ts';
import { createClipRestarter, createInstallGuard, createLineThrottle, installIdleProbe, runInstall, spawnRun, type InstallResult } from './setup-install.ts';
import { downloadFile, httpsGet } from './download.ts';
import { readSettings, settingsFile, writeSettings } from './settings.ts';
import { checkClipFolder } from './clip-folder.ts';
import { createSerialQueue } from './serial-queue.ts';
import { fillStreamerRecord, postStreamer } from './streamer-record.ts';
import { isAuthUrl, isExternalBrowserUrl, isPanelFrameUrl, isTwitchVodUrl } from './external-links.ts';
import { BAD_SENDER, isMainFrame, proxyRequest, send as proxySend, validated } from './engine-proxy.ts';

const startHidden = process.argv.includes('--hidden');
let win: BrowserWindow | null = null;

/** IPC handlers answer only the app's own main frame. */
function handle(channel: string, fn: (...args: any[]) => unknown, deny: () => unknown = () => { throw new Error('bad sender'); }): void {
  ipcMain.handle(channel, (e, ...args) => (isMainFrame(e.senderFrame, win?.webContents.mainFrame) ? fn(...args) : deny()));
}
// Module-level so the Tray is not garbage-collected.
let tray: TrayHandle | null = null;
// Latest update line for the tray; applied when the tray is created later.
let trayUpdateText = '';
let quitting = false;
// An update waits while a stream is live or a clip job (render, intake, fetch) is running.
// Engines (live and clip); statuses are pushed to the UI on every change.
const engines: EngineHandle[] = [];
const engineStatuses = new Map<string, EngineStatus>();
// The clip probe asks only while the clip engine is ours and running; it is idle when the clip port is taken by our own leftover engine (port_in_use/takenByUs): accepted, rare.
const clipIdle = clipProbe(() => engineStatuses.get('clip')?.state === 'running');
// One setup install at a time; app updates wait while one runs.
const installGuard = createInstallGuard();
const idleProbes: IdleProbe[] = [liveProbe(), clipIdle, installIdleProbe(installGuard)];
const CHECK_EVERY_MS = 4 * 60 * 60 * 1000;

function sendEnginesStatus(): void {
  if (win && !win.isDestroyed()) win.webContents.send('engines:status', [...engineStatuses.values()]);
}

function stopEngines(): Promise<void> {
  return stopAll(engines, STOP_ALL_MS, (fn, ms) => setTimeout(fn, ms));
}

function launchEngine(spec: EngineSpec, owner: () => Promise<PortOwner>): EngineHandle {
  const log = {
    info: (msg: string, meta?: Record<string, unknown>) => console.log(`[engine:${spec.name}] ${msg}`, meta ?? ''),
    warn: (msg: string, meta?: Record<string, unknown>) => console.warn(`[engine:${spec.name}] ${msg}`, meta ?? ''),
    error: (msg: string, meta?: Record<string, unknown>) => console.error(`[engine:${spec.name}] ${msg}`, meta ?? ''),
  };
  const handle = startEngine(spec, {
    portOwner: owner,
    now: () => Date.now(),
    setTimer: (fn, ms) => setTimeout(fn, ms),
    clearTimer: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
    log,
    onChange: (status) => {
      const was = engineStatuses.get(status.name)?.state;
      engineStatuses.set(status.name, status);
      sendEnginesStatus();
      if (status.name === 'clip' && status.state === 'running' && was !== 'running') void fillStreamer();
    },
  });
  engines.push(handle);
  return handle;
}

// A PC that streams but never touched the switch (the home PC: on by default) still names itself in the synced `streamer`
// record, so the other PC's Live screen can say where Live runs. A failure is logged once: the record is only a hint.
let streamerWarned = false;
async function fillStreamer(): Promise<void> {
  const r = await fillStreamerRecord(streamsOn(readSettings(settingsFile(app.getPath('userData')))), fetch);
  if (r.result === 'failed' && !streamerWarned) {
    streamerWarned = true;
    console.warn('[engine:clip] could not record this PC as the streamer', r.error);
  }
}

const appPaths = (): AppPaths => ({ isPackaged: app.isPackaged, appPath: app.getAppPath(), execPath: process.execPath });

function startEngines(): void {
  const paths = appPaths();
  if (streamsOn(readSettings(settingsFile(app.getPath('userData'))))) startLiveEngine();
  else setLiveOff();
  void clipQueue.run(() => startClipEngine(paths));
}

// The running live engine (null while the streams role is off), so the role can stop it.
let liveHandle: EngineHandle | null = null;
let streamsRetry: ReturnType<typeof setInterval> | null = null;
const STREAMS_RETRY_MS = 5 * 60 * 1000;

function startLiveEngine(): void {
  const spec = liveEngineSpec(appPaths());
  liveHandle = launchEngine(spec, () => portOwner(spec.port, spec.statusUrl));
}

function setLiveOff(): void {
  engineStatuses.set('live', { name: 'live', state: 'off', reason: 'streams is off on this PC' });
  sendEnginesStatus();
}

async function stopLiveEngine(): Promise<void> {
  const old = liveHandle;
  liveHandle = null;
  if (old) {
    await old.stop();
    const i = engines.indexOf(old);
    if (i >= 0) engines.splice(i, 1);
  }
  setLiveOff();
}

const applyRole = (on: boolean) =>
  applyStreamsRole(on, { isLiveRunning: () => liveHandle !== null, liveIdle: liveProbe(), start: startLiveEngine, stop: stopLiveEngine });

// The switch and the 5-minute retry run one at a time, so a retry tick can never stop an engine the switch just started.
const streamsQueue = createSerialQueue((err) => console.error('[engine:live] streams role failed', err));

/** Runs `job` in the streams queue; its result (or error) goes to the caller, never into the queue. */
function inStreamsQueue<T>(job: () => Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    void streamsQueue.run(() => job().then(resolve, reject));
  });
}

function stopStreamsRetry(): void {
  if (streamsRetry) {
    clearInterval(streamsRetry);
    streamsRetry = null;
  }
}

/** One retry tick: acts only while the saved flag still says off; once the switch-off applies, the streamer record is cleared. */
async function streamsRetryTick(): Promise<void> {
  const outcome = await retryStreamsOff({
    savedOff: () => readSettings(settingsFile(app.getPath('userData'))).streams === false,
    apply: () => applyRole(false),
    stopRetrying: stopStreamsRetry,
  });
  if (outcome === 'applied' && engineStatuses.get('clip')?.state === 'running') void postStreamer(false, fetch);
}

/** Settings, This PC: saves the flag first, then applies it. A switch-off during a live stream waits and is retried every 5 minutes. */
function setStreams(on: boolean): Promise<{ applied: boolean; reason?: string }> {
  return inStreamsQueue(async () => {
    writeSettings(settingsFile(app.getPath('userData')), { streams: on });
    stopStreamsRetry();
    const result = await applyRole(on);
    if (!result.applied && !quitting) {
      streamsRetry = setInterval(() => {
        inStreamsQueue(streamsRetryTick).catch((err) => console.error('[engine:live] streams retry failed', err));
      }, STREAMS_RETRY_MS);
    }
    return result;
  });
}

// The running clip engine, so a folder change can restart it (the live engine is never touched).
let clipHandle: EngineHandle | null = null;

// Start and restart of the clip engine run one at a time: a second folder change during a stop or a Python lookup waits its turn
// (else both would start an engine on port 8765).
const clipQueue = createSerialQueue((err) => console.error('[engine:clip] restart failed', err));

/** Stops the clip engine (if ours) and starts it again from the saved settings. */
async function doRestartClipEngine(): Promise<void> {
  const old = clipHandle;
  clipHandle = null;
  if (old) {
    await old.stop();
    const i = engines.indexOf(old);
    if (i >= 0) engines.splice(i, 1);
  }
  engineStatuses.delete('clip');
  await startClipEngine(appPaths());
}

type PickResult = { ok: true; path: string } | { ok: false; reason: 'cancelled' | 'missing' | 'no_clipeditor' | 'error'; message?: string };
let picking = false;

/** Settings, This PC: choose the ClipEditor folder. A wrong folder is refused with its reason and changes nothing. */
async function pickClipFolder(): Promise<PickResult> {
  if (picking) return { ok: false, reason: 'cancelled' };
  picking = true;
  try {
    const file = settingsFile(app.getPath('userData'));
    const current = readSettings(file).clipData;
    const opts = { title: 'Choose the ClipEditor folder', properties: ['openDirectory' as const], ...(current ? { defaultPath: current } : {}) };
    const picked = win && !win.isDestroyed() ? await dialog.showOpenDialog(win, opts) : await dialog.showOpenDialog(opts);
    const path = picked.filePaths[0];
    if (picked.canceled || !path) return { ok: false, reason: 'cancelled' };
    const check = checkClipFolder(path, existsSync);
    if (!check.ok) return check;
    writeSettings(file, { clipData: path });
    void clipQueue.run(doRestartClipEngine);
    return { ok: true, path };
  } catch (err) {
    return { ok: false, reason: 'error', message: (err as Error).message };
  } finally {
    picking = false;
  }
}

/** The clip engine needs the clipData setting and Python 3.12; without them it only shows why. The live engine never waits for it. */
async function startClipEngine(paths: AppPaths): Promise<void> {
  try {
    const { clipData } = readSettings(settingsFile(app.getPath('userData')));
    const plan = await planClipEngine({ clipData, findPython: () => findPython() });
    if (quitting) return; // the app was quit while Python was being looked up
    if (!plan.start) {
      engineStatuses.set('clip', plan.status);
      sendEnginesStatus();
      return;
    }
    const localAppData = localAppDataDir();
    clipHandle = launchEngine(clipEngineSpec(paths, plan.python, { clipData: plan.clipData, localAppData }), () => engineOwner(CLIP_PORT, CLIP_IDENTITY_URL, clipCodeDir(paths)));
  } catch (err) {
    engineStatuses.set('clip', { name: 'clip', state: 'crashed', reason: (err as Error).message });
    sendEnginesStatus();
  }
}

const localAppDataDir = (): string => process.env.LOCALAPPDATA ?? join(app.getPath('home'), 'AppData', 'Local');

/** Settings, This PC: the real probes behind the setup list. */
function setupDeps(): SetupDeps {
  return {
    findPython: () => findPython(),
    exec: REAL_EXEC,
    exists: existsSync,
    fileSize: (p) => {
      try {
        return statSync(p).size;
      } catch {
        return null;
      }
    },
    listDir: (p) => {
      try {
        return readdirSync(p);
      } catch {
        return [];
      }
    },
    which: (name) => whichOnPath(name, process.env.PATH, existsSync),
    home: app.getPath('home'),
    localAppData: localAppDataDir(),
    ...(process.env.HF_HOME ? { hfHome: process.env.HF_HOME } : {}),
  };
}

// After an install the clip engine restarts only while it is idle (re-checked every 30 s): never in the middle of a render.
const clipRestarter = createClipRestarter({
  clipIdle: () => clipIdle(),
  restart: () => void clipQueue.run(doRestartClipEngine),
  setTimer: (fn, ms) => setTimeout(fn, ms),
  clearTimer: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
});

/** One Install button press: one install at a time; output lines go to the window; python/ffmpeg/packages/gpu restart the clip engine after. */
function installSetup(id: unknown): Promise<InstallResult> {
  if (!isSetupId(id)) return Promise.resolve({ ok: false, error: 'unknown item' });
  return installGuard.run(async () => {
    // Progress bars refresh thousands of times: at most one line per 250 ms reaches the window, the last one always.
    const lines = createLineThrottle(
      (line) => {
        if (win && !win.isDestroyed()) win.webContents.send('setup:line', { id, line });
      },
      { now: () => Date.now(), setTimer: (fn, ms) => setTimeout(fn, ms), clearTimer: (h) => clearTimeout(h as ReturnType<typeof setTimeout>) },
    );
    try {
      const [py, nvidia] = await Promise.all([findPython(), hasNvidia(REAL_EXEC)]);
      const result = await runInstall(id, {
        run: spawnRun(),
        download: downloadFile,
        get: httpsGet,
        clipBusy: async () => (await clipIdle()).busy,
        onLine: lines.push,
        ctx: { ...(py.ok ? { python: py.path } : {}), nvidia, home: app.getPath('home') },
      });
      if (result.ok && result.restartClip) void clipRestarter.request();
      return result;
    } finally {
      lines.flush();
    }
  });
}

function showWindow(): void {
  if (!win || win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

function setupUpdates(): Updater {
  let updater: Updater | null = null;
  const notify = (state: UpdateState): void => {
    if (win && !win.isDestroyed()) {
      win.webContents.send('update:state', { state, error: state === 'error' ? updater?.lastError() : undefined, notes: updater?.releaseNotes() ?? '' });
    }
    trayUpdateText = state === 'waiting' ? waitingText(updater?.lastBusyReason() ?? '') : '';
    tray?.setUpdateStatus(trayUpdateText);
  };
  const setTimer = (fn: () => void, ms: number): (() => void) => {
    const id = setInterval(fn, ms);
    return () => clearInterval(id);
  };
  // electron-updater only works in a packaged app; in dev check() just reports 'none'.
  updater = app.isPackaged
    ? createUpdater({
        autoUpdater: electronUpdater.autoUpdater as unknown as AutoUpdaterLike,
        probes: idleProbes,
        setTimer,
        notify,
        beforeInstall: stopEngines,
      })
    : {
        check: async () => notify('none'),
        installIfIdle: async () => false,
        getState: () => 'none',
        lastBusyReason: () => '',
        lastError: () => '',
        releaseNotes: () => '',
      };
  handle('app:version', () => app.getVersion());
  handle('update:status', () => ({ state: updater.getState(), error: updater.lastError(), notes: updater.releaseNotes() }));
  handle('update:check', () => updater.check());
  handle('update:restart', async () => {
    const installed = await updater.installIfIdle();
    return { installed, reason: updater.lastBusyReason() };
  });
  const u = updater;
  void u.check();
  if (app.isPackaged) setInterval(() => void u.check(), CHECK_EVERY_MS);
  return u;
}

function createWindow(iconPath: string): BrowserWindow {
  const w = new BrowserWindow({
    width: 1280,
    height: 800,
    show: false,
    title: 'WesleyNederpel Stream App',
    icon: iconPath,
    backgroundColor: '#0f1115',
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      preload: join(import.meta.dirname, 'preload.cjs'),
    },
  });
  w.webContents.on('did-finish-load', sendEnginesStatus);
  // The window only ever shows our own UI file; the embedded panel (an iframe) keeps its own navigation.
  w.webContents.on('will-navigate', (event) => event.preventDefault());
  // The embedded panel's login buttons open in the system browser (OAuth redirects to localhost:4790), and so do the
  // Activity screen's Twitch VOD links; nothing else opens.
  w.webContents.setWindowOpenHandler(({ url }) => {
    if (isExternalBrowserUrl(url) || isAuthUrl(url) || isTwitchVodUrl(url)) void shell.openExternal(url);
    return { action: 'deny' };
  });
  w.webContents.on('will-frame-navigate', (event) => {
    if (!event.isMainFrame && !isPanelFrameUrl(event.url)) event.preventDefault();
  });
  void w.loadFile(join(import.meta.dirname, '..', 'ui', 'index.html'));
  // Closing hides to the tray; only tray Quit really exits.
  w.on('close', (event) => {
    if (!quitting) {
      event.preventDefault();
      w.hide();
    }
  });
  return w;
}

if (!acquireSingleInstance(app, showWindow)) {
  app.quit();
} else {
  void app.whenReady().then(() => {
    const iconPath = join(import.meta.dirname, '..', 'assets', 'icon.ico');
    if (app.isPackaged) app.setLoginItemSettings({ openAtLogin: true, args: ['--hidden'] });
    handle('engine:request', (req: unknown) => proxyRequest(validated(req), { send: proxySend }), () => BAD_SENDER);
    handle('engines:get', () => [...engineStatuses.values()]);
    handle('settings:get', () => {
      const s = readSettings(settingsFile(app.getPath('userData')));
      return { ...s, streams: streamsOn(s) };
    });
    handle('settings:setStreams', (on: unknown) => setStreams(on === true), () => ({ applied: false, reason: 'bad_sender' }));
    handle('settings:pickClipFolder', () => pickClipFolder());
    handle('setup:check', () => checkSetup(setupDeps()));
    handle('setup:install', (id: unknown) => installSetup(id), () => ({ ok: false, error: 'bad sender' }));
    win = createWindow(iconPath);
    startEngines();
    const updater = setupUpdates();
    tray = createTray(iconPath, {
      open: showWindow,
      checkForUpdates: () => void updater.check(),
      quit: () => {
        quitting = true;
        app.quit();
      },
    });
    tray.setUpdateStatus(trayUpdateText);
    if (!startHidden) win.once('ready-to-show', showWindow);
  });
  // Stay alive in the tray when every window is hidden/closed.
  app.on('window-all-closed', () => {});
  // Quit waits for the engines to stop (graceful, force-killed after 10 s), then really exits.
  let stopRequested = false;
  let enginesStopped = false;
  app.on('before-quit', (event) => {
    quitting = true;
    if (enginesStopped || engines.length === 0) return;
    event.preventDefault();
    if (stopRequested) return; // already stopping: ignore repeated quit requests
    stopRequested = true;
    void stopEngines().then(() => {
      enginesStopped = true;
      app.quit();
    });
  });
}
