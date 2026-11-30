import { app, BrowserWindow, type Tray } from 'electron';
import { join } from 'node:path';
import { acquireSingleInstance } from './single-instance.ts';
import { createTray } from './tray.ts';

const startHidden = process.argv.includes('--hidden');
let win: BrowserWindow | null = null;
// Module-level so the Tray is not garbage-collected.
let tray: Tray | null = null;
let quitting = false;

function showWindow(): void {
  if (!win) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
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
    webPreferences: { contextIsolation: true, nodeIntegration: false },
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
    win = createWindow(iconPath);
    tray = createTray(iconPath, {
      open: showWindow,
      quit: () => {
        quitting = true;
        app.quit();
      },
    });
    if (!startHidden) win.once('ready-to-show', showWindow);
  });
  // Stay alive in the tray when every window is hidden/closed.
  app.on('window-all-closed', () => {});
  app.on('before-quit', () => {
    quitting = true;
  });
}
