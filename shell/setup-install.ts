import { execFile, spawn as nodeSpawn } from 'node:child_process';
import { existsSync, mkdirSync, renameSync, rmSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { downloadFile, fetchJson, isAllowedUrl, type HttpsGet } from './download.ts';
import type { IdleProbe } from './idle.ts';
import { PYTHON_DOWNLOAD_URL } from './python.ts';
import { FFMPEG_DOWNLOAD_URL, toolsDir, voiceModelPath, VOICE_MODEL_SIZE, type SetupId } from './setup-check.ts';

export type InstallStep =
  | { kind: 'run'; file: string; args: string[] }
  | { kind: 'download'; url: string; to: string; size?: number }
  | { kind: 'githubAsset'; api: string; pattern: RegExp; to: string; unzip: string };
export type InstallCtx = { python?: string; nvidia: boolean; home: string };
export type InstallResult = { ok: true; restartClip: boolean } | { ok: false; error: string; manualUrl?: string };
/** Runs a program; output lines go to onLine. Resolves with the exit code; rejects with the spawn error (ENOENT) or ETIMEDOUT. */
export type RunFn = (file: string, args: string[], onLine: (line: string) => void, timeoutMs: number) => Promise<{ code: number }>;

export interface InstallDeps {
  run: RunFn;
  download: typeof downloadFile;
  get: HttpsGet;
  /** True while the clip engine runs a job (render, intake, fetch). */
  clipBusy(): Promise<boolean>;
  onLine(line: string): void;
  ctx: InstallCtx;
}

export const INSTALL_TIMEOUT_MS = 900_000;
const WINGET_FLAGS = ['--silent', '--accept-package-agreements', '--accept-source-agreements'];
const PIP_INSTALL = ['-m', 'pip', 'install', '--user'];
const CUBLAS = 'nvidia-cublas-cu12';
const CLOUDFLARED_URL = 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe';
const VOICE_URL = 'https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx';
const TWITCH_DL_API = 'https://api.github.com/repos/lay295/TwitchDownloader/releases/latest';
// Windows' own bsdtar (it unzips); never a Git-for-Windows GNU tar that happens to be on PATH.
const TAR = process.env['SystemRoot'] ? join(process.env['SystemRoot'], 'System32', 'tar.exe') : 'tar';

/** Installs that touch what the clip engine runs on wait while it is busy (the same rule as app updates). */
const WAITS_FOR_CLIP: ReadonlySet<SetupId> = new Set(['python', 'ffmpeg', 'packages', 'gpu', 'whisper']);
const NEEDS_PYTHON: ReadonlySet<SetupId> = new Set(['packages', 'gpu', 'whisper']);
const RESTART_CLIP: ReadonlySet<SetupId> = new Set(['python', 'ffmpeg', 'packages', 'gpu']);
// winget "already installed" / "no newer version" (0x8A15002B, 0x8A150061) as signed int32. Node reports the exit code
// unsigned (2316632107), so compare `code | 0`.
const WINGET_ALREADY_INSTALLED: ReadonlySet<number> = new Set([0x8a15002b | 0, 0x8a150061 | 0]);
const MANUAL_URL: Partial<Record<SetupId, string>> = { python: PYTHON_DOWNLOAD_URL, ffmpeg: FFMPEG_DOWNLOAD_URL };

/** The steps that install one setup item (pure). Python steps need `ctx.python`. */
export function installSteps(id: SetupId, ctx: InstallCtx): InstallStep[] {
  const py = ctx.python ?? 'python';
  switch (id) {
    case 'python':
      return [{ kind: 'run', file: 'winget', args: ['install', '--id', 'Python.Python.3.12', '-e', '--scope', 'user', ...WINGET_FLAGS] }];
    case 'ffmpeg':
      return [{ kind: 'run', file: 'winget', args: ['install', '--id', 'Gyan.FFmpeg', '-e', ...WINGET_FLAGS] }];
    case 'packages':
      return [{ kind: 'run', file: py, args: [...PIP_INSTALL, 'faster-whisper', 'yt-dlp', 'discord.py', ...(ctx.nvidia ? [CUBLAS] : [])] }];
    case 'gpu':
      return [{ kind: 'run', file: py, args: [...PIP_INSTALL, CUBLAS] }];
    case 'whisper':
      return [{ kind: 'run', file: py, args: ['-c', "from faster_whisper import download_model; download_model('large-v3'); download_model('large-v3-turbo')"] }];
    case 'voice':
      return [{ kind: 'download', url: VOICE_URL, to: voiceModelPath(ctx.home), size: VOICE_MODEL_SIZE }];
    case 'chat':
      return [
        {
          kind: 'githubAsset',
          api: TWITCH_DL_API,
          pattern: /^TwitchDownloaderCLI-[\d.]+-Windows-x64\.zip$/,
          to: join(toolsDir(ctx.home), 'TwitchDownloaderCLI.exe'),
          unzip: 'TwitchDownloaderCLI.exe',
        },
      ];
    case 'tunnel':
      return [{ kind: 'download', url: CLOUDFLARED_URL, to: join(toolsDir(ctx.home), 'cloudflared.exe') }];
  }
}

class StepError extends Error {}

/** Progress as output lines: each new percent (or MB when the size is unknown). */
function progressLines(onLine: (line: string) => void): (done: number, total: number | null) => void {
  let last = '';
  return (done, total) => {
    const line = total ? `Downloading ${Math.floor((done / total) * 100)}%` : `Downloading ${Math.floor(done / 1_048_576)} MB`;
    if (line !== last) onLine((last = line));
  };
}

async function runStep(step: InstallStep, deps: InstallDeps): Promise<void> {
  if (step.kind === 'run') {
    let code: number;
    try {
      ({ code } = await deps.run(step.file, step.args, deps.onLine, INSTALL_TIMEOUT_MS));
    } catch (err) {
      const e = err as NodeJS.ErrnoException;
      if (e.code === 'ETIMEDOUT') throw new StepError('timed out');
      if (e.code === 'ENOENT') throw new StepError(step.file === 'winget' ? 'winget is not available' : `${basename(step.file)} could not start`);
      throw new StepError(e.message);
    }
    if (code !== 0 && !(step.file === 'winget' && WINGET_ALREADY_INSTALLED.has(code | 0))) throw new StepError(`failed (exit code ${code})`);
    return;
  }
  if (step.kind === 'download') {
    await deps.download(step.url, step.to, { ...(step.size !== undefined ? { size: step.size } : {}), get: deps.get, onProgress: progressLines(deps.onLine) });
    return;
  }
  const release = (await fetchJson(step.api, { get: deps.get, headers: { Accept: 'application/vnd.github+json' } })) as { assets?: unknown };
  const assets = Array.isArray(release.assets) ? (release.assets as Array<{ name?: unknown; browser_download_url?: unknown }>) : [];
  const asset = assets.find((a) => typeof a.name === 'string' && step.pattern.test(a.name) && typeof a.browser_download_url === 'string');
  if (!asset) throw new StepError('no Windows download in the latest release');
  const url = asset.browser_download_url as string;
  if (!isAllowedUrl(url)) throw new StepError(`refused url: ${url}`);
  const zip = `${step.to}.zip`;
  const dir = `${step.to}.unzip`;
  try {
    mkdirSync(dirname(step.to), { recursive: true });
    await deps.download(url, zip, { get: deps.get, onProgress: progressLines(deps.onLine) });
    rmSync(dir, { recursive: true, force: true });
    mkdirSync(dir, { recursive: true });
    await runStep({ kind: 'run', file: TAR, args: ['-xf', zip, '-C', dir, step.unzip] }, deps);
    const exe = join(dir, step.unzip);
    if (!existsSync(exe)) throw new StepError(`the download had no ${step.unzip}`);
    renameSync(exe, step.to);
  } finally {
    rmSync(zip, { force: true });
    rmSync(dir, { recursive: true, force: true });
  }
}

/** Installs one setup item. Never throws: every failure is `{ ok: false, error }` (python/ffmpeg also name the manual download). */
export async function runInstall(id: SetupId, deps: InstallDeps): Promise<InstallResult> {
  if (WAITS_FOR_CLIP.has(id) && (await deps.clipBusy())) return { ok: false, error: 'waits for the clip job to finish' };
  if (NEEDS_PYTHON.has(id) && !deps.ctx.python) return { ok: false, error: 'needs Python 3.12 first' };
  try {
    for (const step of installSteps(id, deps.ctx)) await runStep(step, deps);
    return { ok: true, restartClip: RESTART_CLIP.has(id) };
  } catch (err) {
    const manualUrl = MANUAL_URL[id];
    return { ok: false, error: (err as Error).message, ...(manualUrl ? { manualUrl } : {}) };
  }
}

export type InstallGuard = { run(fn: () => Promise<InstallResult>): Promise<InstallResult>; busy(): boolean };

/** One install at a time: a second one while one runs is answered at once. */
export function createInstallGuard(): InstallGuard {
  let busy = false;
  return {
    busy: () => busy,
    async run(fn) {
      if (busy) return { ok: false, error: 'another install is running' };
      busy = true;
      try {
        return await fn();
      } finally {
        busy = false;
      }
    },
  };
}

/** App updates wait while a setup install runs (an update would cut it off). */
export function installIdleProbe(guard: Pick<InstallGuard, 'busy'>): IdleProbe {
  return async () => (guard.busy() ? { busy: true, reason: 'setup install' } : { busy: false });
}

export const LINE_THROTTLE_MS = 250;

/**
 * Output lines to the window, at most one per `intervalMs`, keeping the latest (a CR-refreshed progress bar prints
 * thousands). `flush` sends the waiting line at once: call it when the install ends so the last line always arrives.
 */
export function createLineThrottle(
  send: (line: string) => void,
  clock: { now(): number; setTimer(fn: () => void, ms: number): unknown; clearTimer(h: unknown): void },
  intervalMs: number = LINE_THROTTLE_MS,
): { push(line: string): void; flush(): void } {
  let lastSent = -Infinity;
  let pending: string | null = null;
  let timer: unknown = null;
  const sendNow = (line: string): void => {
    pending = null;
    lastSent = clock.now();
    send(line);
  };
  return {
    push(line) {
      if (timer === null && clock.now() - lastSent >= intervalMs) return sendNow(line);
      pending = line;
      if (timer === null) {
        timer = clock.setTimer(() => {
          timer = null;
          if (pending !== null) sendNow(pending);
        }, lastSent + intervalMs - clock.now());
      }
    },
    flush() {
      if (timer !== null) clock.clearTimer(timer);
      timer = null;
      if (pending !== null) sendNow(pending);
    },
  };
}

const LINE_MAX = 300;
const SPINNER = /^[-\\|/]$/;

/** `taskkill /T /F /PID <pid>`: the whole tree, so an msiexec or pip child of a timed-out step stops too. */
const realKillTree = (pid: number): void => {
  execFile('taskkill', ['/T', '/F', '/PID', String(pid)], { windowsHide: true }, () => {});
};

/** The real RunFn: spawns without a window, splits stdout/stderr on CR or LF, kills the process tree after `timeoutMs`. */
export function spawnRun(
  opts: {
    spawn?: typeof nodeSpawn;
    setTimer?: (fn: () => void, ms: number) => unknown;
    clearTimer?: (h: unknown) => void;
    killTree?: (pid: number) => void;
  } = {},
): RunFn {
  const spawn = opts.spawn ?? nodeSpawn;
  const killTree = opts.killTree ?? realKillTree;
  const setTimer = opts.setTimer ?? ((fn, ms) => setTimeout(fn, ms));
  const clearTimer = opts.clearTimer ?? ((h) => clearTimeout(h as ReturnType<typeof setTimeout>));
  return (file, args, onLine, timeoutMs) =>
    new Promise((resolve, reject) => {
      const partial = new Map<unknown, string>();
      const emit = (line: string): void => {
        const t = line.trim();
        if (t && !SPINNER.test(t)) onLine(t.slice(0, LINE_MAX));
      };
      const flush = (): void => {
        for (const rest of partial.values()) emit(rest);
        partial.clear();
      };
      let settled = false;
      const child = spawn(file, args, { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
      for (const stream of [child.stdout, child.stderr]) {
        stream?.on('data', (chunk: Buffer) => {
          const parts = ((partial.get(stream) ?? '') + chunk.toString('utf8')).split(/\r\n|\r|\n/);
          partial.set(stream, parts.pop() ?? '');
          parts.forEach(emit);
        });
      }
      const timer = setTimer(() => {
        if (settled) return;
        settled = true;
        flush();
        if (child.pid !== undefined) killTree(child.pid);
        else child.kill();
        reject(Object.assign(new Error('timed out'), { code: 'ETIMEDOUT' }));
      }, timeoutMs);
      child.on('error', (err) => {
        if (settled) return;
        settled = true;
        clearTimer(timer);
        reject(err);
      });
      child.on('close', (code: number | null) => {
        if (settled) return;
        settled = true;
        clearTimer(timer);
        flush();
        resolve({ code: code ?? -1 });
      });
    });
}

export const CLIP_RESTART_RETRY_MS = 30_000;

export interface ClipRestarterDeps {
  clipIdle(): Promise<{ busy: boolean }>;
  /** Runs the restart (through clipQueue in main). */
  restart(): void;
  setTimer(fn: () => void, ms: number): unknown;
  clearTimer(h: unknown): void;
}

/**
 * The clip engine restart after an install: at once when the clip engine is idle, else re-checked every 30 s until it is
 * (a failing probe counts as busy). A request while one already waits adds nothing: one pending check at most.
 */
export function createClipRestarter(deps: ClipRestarterDeps): { request(): Promise<void> } {
  let pending = false;
  let timer: unknown = null;
  const attempt = async (): Promise<void> => {
    let busy = true;
    try {
      busy = (await deps.clipIdle()).busy;
    } catch {
      // unreadable: treat as busy
    }
    if (busy) {
      timer = deps.setTimer(() => {
        timer = null;
        void attempt();
      }, CLIP_RESTART_RETRY_MS);
      return;
    }
    if (timer !== null) deps.clearTimer(timer);
    timer = null;
    pending = false;
    deps.restart();
  };
  return {
    async request() {
      if (pending) return;
      pending = true;
      await attempt();
    },
  };
}
