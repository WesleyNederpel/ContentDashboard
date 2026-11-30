import { app, BrowserWindow, ipcMain } from 'electron';
import electronUpdater from 'electron-updater';
import { join } from 'node:path';
import { acquireSingleInstance } from './single-instance.ts';
import { createTray, type TrayHandle } from './tray.ts';
import { createUpdater, type AutoUpdaterLike, type UpdateState, type Updater } from './updater.ts';
import type { IdleProbe } from './idle.ts';
import type { EngineStatus } from './engines.ts';

const startHidden = process.argv.includes('--hidden');
let win: BrowserWindow | null = null;
// Module-level so the Tray is not garbage-collected.
let tray: TrayHandle | null = null;
// Latest update line for the tray; applied when the tray is created later.
let trayUpdateText = '';
let quitting = false;
// Phase 1 has no probes (always idle); later phases add "live", "rendering", ...
const idleProbes: IdleProbe[] = [];
// No real engines yet (Task 5 adds live, Task 8 clip); statuses are pushed to the UI on every change.
const engineStatuses = new Map<string, EngineStatus>();
const CHECK_EVERY_MS = 4 * 60 * 60 * 1000;

function sendEnginesStatus(): void {
  if (win && !win.isDestroyed()) win.webContents.send('engines:status', [...engineStatuses.values()]);
}

function showWindow(): void {
  if (!win) return;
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
    trayUpdateText = state === 'waiting' ? 'Update ready, installs after the stream' : '';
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
      })
    : {
        check: async () => notify('none'),
        installIfIdle: async () => false,
        getState: () => 'none',
        lastBusyReason: () => '',
        lastError: () => '',
        releaseNotes: () => '',
      };
  ipcMain.handle('app:version', () => app.getVersion());
  ipcMain.handle('update:status', () => ({ state: updater.getState(), error: updater.lastError(), notes: updater.releaseNotes() }));
  ipcMain.handle('update:check', () => updater.check());
  ipcMain.handle('update:restart', async () => {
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
    win = createWindow(iconPath);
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
  app.on('before-quit', () => {
    quitting = true;
  });
}
