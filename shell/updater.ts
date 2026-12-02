import { canInstallNow, type IdleProbe } from './idle.ts';

export type UpdateState = 'none' | 'checking' | 'downloading' | 'ready' | 'waiting' | 'error';

/** The subset of electron-updater's autoUpdater we use (so tests can fake it). */
export interface AutoUpdaterLike {
  autoDownload: boolean;
  autoInstallOnAppQuit: boolean;
  on(event: string, listener: (...args: any[]) => void): unknown;
  checkForUpdates(): Promise<unknown>;
  quitAndInstall(isSilent?: boolean, isForceRunAfter?: boolean): void;
}

export interface UpdaterDeps {
  autoUpdater: AutoUpdaterLike;
  probes: IdleProbe[];
  /** Repeating timer; returns a function that cancels it. */
  setTimer: (fn: () => void, ms: number) => () => void;
  notify: (state: UpdateState) => void;
  /** Runs (and is awaited) just before quitAndInstall, e.g. to stop the engines so the installer finds no running child. Failures are ignored. */
  beforeInstall?: () => Promise<void>;
}

export interface Updater {
  check(): Promise<void>;
  installIfIdle(): Promise<boolean>;
  getState(): UpdateState;
  lastBusyReason(): string;
  lastError(): string;
  releaseNotes(): string;
}

const POLL_MS = 60_000;

/** electron-updater gives notes as a string, an array of {version, note} or null; we keep plain text. */
export function notesToText(raw: unknown): string {
  const strip = (t: string): string => t.replace(/<[^>]*>/g, '').trim();
  if (typeof raw === 'string') return strip(raw);
  if (Array.isArray(raw)) {
    return raw
      .map((e: { version?: unknown; note?: unknown }) => {
        const note = typeof e?.note === 'string' ? strip(e.note) : '';
        const version = typeof e?.version === 'string' ? e.version : '';
        return version && note ? `${version}\n${note}` : note || version;
      })
      .filter(Boolean)
      .join('\n\n');
  }
  return '';
}

function shortMessage(e: unknown): string {
  const m = e instanceof Error ? e.message : String(e);
  return m.split('\n')[0]!.slice(0, 120);
}

export function createUpdater(deps: UpdaterDeps): Updater {
  const { autoUpdater, probes } = deps;
  autoUpdater.autoDownload = true;
  autoUpdater.autoInstallOnAppQuit = false;

  let state: UpdateState = 'none';
  let downloaded = false;
  let installing = false;
  let busyReason = '';
  let errorText = '';
  let notes = '';
  let cancelPoll: (() => void) | null = null;

  const set = (s: UpdateState): void => {
    state = s;
    deps.notify(s);
  };
  const stopPoll = (): void => {
    cancelPoll?.();
    cancelPoll = null;
  };

  async function installIfIdle(): Promise<boolean> {
    if (!downloaded || installing) return false;
    const r = await canInstallNow(probes);
    // Another caller may have started the install while we were awaiting the probes.
    if (installing) return false;
    if (!r.ok) {
      const reasonChanged = busyReason !== (r.reason ?? 'unknown');
      busyReason = r.reason ?? 'unknown';
      if (state !== 'waiting' || reasonChanged) set('waiting'); // a new reason re-notifies: the tray text names it
      cancelPoll ??= deps.setTimer(() => void installIfIdle(), POLL_MS);
      return false;
    }
    installing = true;
    busyReason = '';
    stopPoll();
    set('ready');
    try {
      await deps.beforeInstall?.();
    } catch {
      // Install anyway: a stuck engine must not block the update.
    }
    try {
      autoUpdater.quitAndInstall(true, true);
    } catch (e) {
      installing = false;
      errorText = shortMessage(e);
      set('error');
      return false;
    }
    return true;
  }

  autoUpdater.on('checking-for-update', () => set('checking'));
  autoUpdater.on('update-available', (info?: { releaseNotes?: unknown }) => {
    notes = notesToText(info?.releaseNotes);
    set('downloading');
  });
  autoUpdater.on('download-progress', () => set('downloading'));
  autoUpdater.on('update-not-available', () => set('none'));
  autoUpdater.on('update-downloaded', (info?: { releaseNotes?: unknown }) => {
    if (info?.releaseNotes !== undefined) notes = notesToText(info.releaseNotes);
    downloaded = true;
    void installIfIdle();
  });
  autoUpdater.on('error', (e: unknown) => {
    errorText = shortMessage(e);
    if (installing) {
      // The installer did not start: allow another try.
      installing = false;
      set('error');
      return;
    }
    // After the download the update is still there: keep waiting/ready.
    if (!downloaded) set('error');
  });

  return {
    async check() {
      if (downloaded) return;
      set('checking');
      try {
        await autoUpdater.checkForUpdates();
      } catch (e) {
        errorText = shortMessage(e);
        set('error');
      }
    },
    installIfIdle,
    getState: () => state,
    lastBusyReason: () => busyReason,
    lastError: () => errorText,
    releaseNotes: () => notes,
  };
}

/** The tray/status line while an update waits: names what it waits for (`reason` is an idle probe's reason). */
export function waitingText(reason: string): string {
  if (reason === 'live') return 'Update ready, installs after the stream';
  if (reason === 'clip job') return 'Update ready, installs when the clip job is done';
  if (reason === 'setup install') return 'Update ready, installs when the setup install is done';
  return 'Update ready, installs when the app is idle';
}
