import { execFile, spawn as nodeSpawn, type ChildProcess } from 'node:child_process';
import { closeSync, existsSync, mkdirSync, openSync, readSync, renameSync, rmSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import type { EngineSpec, EngineStatus } from './engines.ts';
import type { AppPaths } from './live-engine.ts';

export const CLIP_PORT = 8765;
/** `GET /api/engine` answers `{engine: true, code}` only on the --engine dashboard, 404 on a normal one (dashboard.py). */
export const CLIP_IDENTITY_URL = `http://127.0.0.1:${CLIP_PORT}/api/engine`;

export const PYTHON_DOWNLOAD_URL = 'https://www.python.org/downloads/release/python-3128/';

export type ExecFn = (file: string, args: string[]) => Promise<{ stdout: string }>;
export type PythonResult = { ok: true; path: string; version: string } | { ok: false; reason: 'not_found' | 'wrong_version' };

export const REAL_EXEC: ExecFn = (file, args) =>
  new Promise((resolve, reject) => {
    execFile(file, args, { windowsHide: true, timeout: 10_000 }, (err, stdout) => (err ? reject(err) : resolve({ stdout })));
  });

// Prints the interpreter's own path and version, so `py -3.12` and `python` are judged by what they really are.
const PROBE_CODE = 'import sys; print(sys.executable); print("%d.%d.%d" % sys.version_info[:3])';

/**
 * Python 3.12.x for the clip engine: tries `py -3.12`, then `python`, then `<LOCALAPPDATA>\Programs\Python\Python312\python.exe`
 * (the first that really is 3.12 wins).
 * Something that ran but is another version is `wrong_version`; nothing that ran (or only the Microsoft Store stub,
 * which prints no version) is `not_found`.
 */
export async function findPython(exec: ExecFn = REAL_EXEC, localAppData: string | undefined = process.env.LOCALAPPDATA): Promise<PythonResult> {
  let sawOther = false;
  // The winget --scope user install location: found even when this process's PATH predates the install.
  const candidates: Array<readonly [string, readonly string[]]> = [['py', ['-3.12']], ['python', []]];
  if (localAppData) candidates.push([join(localAppData, 'Programs', 'Python', 'Python312', 'python.exe'), []]);
  for (const [file, pre] of candidates) {
    let stdout: string;
    try {
      ({ stdout } = await exec(file, [...pre, '-c', PROBE_CODE]));
    } catch {
      continue;
    }
    const lines = stdout.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    const version = lines.at(-1) ?? '';
    const path = lines.at(-2);
    if (!path || !/^\d+\.\d+\.\d+$/.test(version)) continue;
    if (/^3\.12\./.test(version)) return { ok: true, path, version };
    sawOther = true;
  }
  return { ok: false, reason: sawOther ? 'wrong_version' : 'not_found' };
}

/** Where the clip engine's code lives: the repo copy in dev, `resources\engines\clip` (electron-builder extraResources) when packaged. */
export function clipCodeDir(app: AppPaths): string {
  return app.isPackaged ? join(dirname(app.appPath), 'engines', 'clip') : join(app.appPath, 'engines', 'clip');
}

export interface ClipSpecOptions {
  /** Settings `clipData`: the ClipEditor data folder. */
  clipData: string;
  /** %LOCALAPPDATA%: the bytecode cache and the engine log go under its StreamApp folder, never next to the installed code. */
  localAppData: string;
  baseEnv?: NodeJS.ProcessEnv;
  spawn?: typeof nodeSpawn;
  /** `taskkill /PID <pid> /F` (the engine only); true when it succeeded. */
  killPid?: (pid: number) => Promise<boolean>;
}

/** taskkill arguments for the engine pid. Deliberately no /T: see forceKill. */
export const taskkillArgs = (pid: number): string[] => ['/PID', String(pid), '/F'];

const realKillPid = (pid: number): Promise<boolean> =>
  new Promise((resolve) => {
    execFile('taskkill', taskkillArgs(pid), { windowsHide: true }, (err) => resolve(!err));
  });

const LOG_MAX_BYTES = 5 * 1024 * 1024;
const LOG_LINE_MAX = 200;
const LOG_TAIL_BYTES = 8 * 1024;

/** Opens the engine log for appending (rotating it to clip-engine.1.log above 5 MB); the fd is for the child's stdout and stderr. */
function openEngineLog(file: string): number {
  mkdirSync(dirname(file), { recursive: true });
  try {
    if (statSync(file).size > LOG_MAX_BYTES) {
      const old = file.replace(/\.log$/, '.1.log');
      rmSync(old, { force: true });
      renameSync(file, old);
    }
  } catch {
    // No log yet (or it cannot be rotated): append to what is there.
  }
  return openSync(file, 'a');
}

/** The last non-empty line of the log's tail, at most 200 chars; undefined without a log. */
function lastLogLine(file: string): string | undefined {
  if (!existsSync(file)) return undefined;
  const fd = openSync(file, 'r');
  try {
    const size = statSync(file).size;
    const len = Math.min(size, LOG_TAIL_BYTES);
    const buf = Buffer.alloc(len);
    readSync(fd, buf, 0, len, size - len);
    const line = buf.toString('utf8').split(/\r?\n/).map((l) => l.trim()).filter(Boolean).at(-1);
    return line?.slice(0, LOG_LINE_MAX);
  } finally {
    closeSync(fd);
  }
}

export function clipEngineSpec(app: AppPaths, python: string, opts: ClipSpecOptions): EngineSpec {
  const script = join(clipCodeDir(app), 'scripts', 'dashboard.py');
  const spawn = opts.spawn ?? nodeSpawn;
  const killPid = opts.killPid ?? realKillPid;
  const logFile = join(opts.localAppData, 'StreamApp', 'logs', 'clip-engine.log');
  return {
    name: 'clip',
    port: CLIP_PORT,
    statusUrl: CLIP_IDENTITY_URL,
    takenByUs: 'another clip engine is already running',
    spawn(): ChildProcess {
      // Output goes to the log, so a startup crash (import error, bad clipData) says why. Without a usable log: no output.
      let fd: number | null = null;
      try {
        fd = openEngineLog(logFile);
      } catch {
        fd = null;
      }
      try {
        const child = spawn(python, ['-B', script, '--engine'], {
          env: {
            ...(opts.baseEnv ?? process.env),
            CLIPEDITOR_DATA: opts.clipData,
            PYTHONPYCACHEPREFIX: join(opts.localAppData, 'StreamApp', 'pycache'),
          },
          // stdin stays a pipe: closing it is the graceful stop (dashboard.py --engine stops on EOF).
          stdio: ['pipe', fd ?? 'ignore', fd ?? 'ignore'],
          windowsHide: true,
        });
        child.stdin?.on('error', () => {}); // EPIPE once the child is gone
        return child;
      } finally {
        if (fd !== null) closeSync(fd); // the child has its own copy of the handle
      }
    },
    stop(child) {
      child.stdin?.end();
    },
    // Kills only the engine pid, NOT its tree: the stream workers (vod.py / fetch.py) that vod.launch starts as children
    // in their own process group must survive an engine stop (they resume on their own). Renders are already aborted by the
    // engine's graceful stop (jobs.abort tree-kills them); a hung engine that leaves a render behind is covered by
    // reconcile_rendering on the next start.
    forceKill(child) {
      const fallback = (): void => void child.kill();
      if (child.pid === undefined) return fallback();
      killPid(child.pid).then((ok) => (ok ? undefined : fallback()), fallback);
    },
    lastOutput() {
      return lastLogLine(logFile);
    },
  };
}

export type ClipPlan = { start: true; python: string; clipData: string } | { start: false; status: EngineStatus };

/**
 * Whether the clip engine can start: it needs the `clipData` setting and Python 3.12. When it cannot, the plan is the
 * status to show (off 'not configured' / missing_runtime). It never touches the live engine.
 */
export async function planClipEngine(input: { clipData: string | undefined; findPython: () => Promise<PythonResult> }): Promise<ClipPlan> {
  const clipData = input.clipData?.trim();
  if (!clipData) return { start: false, status: { name: 'clip', state: 'off', reason: 'not configured' } };
  const py = await input.findPython();
  if (!py.ok) {
    const reason =
      py.reason === 'not_found'
        ? `Python 3.12 not found. Install it from ${PYTHON_DOWNLOAD_URL} (or: winget install Python.Python.3.12)`
        : `Python 3.12 is needed, but another Python version was found. Install 3.12 from ${PYTHON_DOWNLOAD_URL}`;
    return { start: false, status: { name: 'clip', state: 'missing_runtime', reason } };
  }
  return { start: true, python: py.path, clipData };
}
