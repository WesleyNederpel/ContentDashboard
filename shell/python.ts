import { execFile, spawn as nodeSpawn, type ChildProcess } from 'node:child_process';
import { dirname, join } from 'node:path';
import type { EngineSpec, EngineStatus } from './engines.ts';
import type { AppPaths } from './live-engine.ts';

export const CLIP_PORT = 8765;
/** `GET /api/engine` answers `{engine: true, code}` only on the --engine dashboard, 404 on a normal one (dashboard.py). */
export const CLIP_IDENTITY_URL = `http://127.0.0.1:${CLIP_PORT}/api/engine`;

export const PYTHON_DOWNLOAD_URL = 'https://www.python.org/downloads/release/python-3128/';

export type ExecFn = (file: string, args: string[]) => Promise<{ stdout: string }>;
export type PythonResult = { ok: true; path: string; version: string } | { ok: false; reason: 'not_found' | 'wrong_version' };

const REAL_EXEC: ExecFn = (file, args) =>
  new Promise((resolve, reject) => {
    execFile(file, args, { windowsHide: true, timeout: 10_000 }, (err, stdout) => (err ? reject(err) : resolve({ stdout })));
  });

// Prints the interpreter's own path and version, so `py -3.12` and `python` are judged by what they really are.
const PROBE_CODE = 'import sys; print(sys.executable); print("%d.%d.%d" % sys.version_info[:3])';

/**
 * Python 3.12.x for the clip engine: tries `py -3.12`, then `python` (the first that really is 3.12 wins).
 * Something that ran but is another version is `wrong_version`; nothing that ran (or only the Microsoft Store stub,
 * which prints no version) is `not_found`.
 */
export async function findPython(exec: ExecFn = REAL_EXEC): Promise<PythonResult> {
  let sawOther = false;
  for (const [file, pre] of [['py', ['-3.12']], ['python', []]] as const) {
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
  /** %LOCALAPPDATA%: the bytecode cache goes under it, never next to the installed code. */
  localAppData: string;
  baseEnv?: NodeJS.ProcessEnv;
  spawn?: typeof nodeSpawn;
  /** `taskkill /PID <pid> /T /F`; true when it succeeded. */
  killTree?: (pid: number) => Promise<boolean>;
}

const realKillTree = (pid: number): Promise<boolean> =>
  new Promise((resolve) => {
    execFile('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true }, (err) => resolve(!err));
  });

export function clipEngineSpec(app: AppPaths, python: string, opts: ClipSpecOptions): EngineSpec {
  const script = join(clipCodeDir(app), 'scripts', 'dashboard.py');
  const spawn = opts.spawn ?? nodeSpawn;
  const killTree = opts.killTree ?? realKillTree;
  return {
    name: 'clip',
    port: CLIP_PORT,
    statusUrl: CLIP_IDENTITY_URL,
    spawn(): ChildProcess {
      const child = spawn(python, ['-B', script, '--engine'], {
        env: {
          ...(opts.baseEnv ?? process.env),
          CLIPEDITOR_DATA: opts.clipData,
          PYTHONPYCACHEPREFIX: join(opts.localAppData, 'StreamApp', 'pycache'),
        },
        // stdin stays a pipe: closing it is the graceful stop (dashboard.py --engine stops on EOF).
        stdio: ['pipe', 'ignore', 'ignore'],
        windowsHide: true,
      });
      child.stdin?.on('error', () => {}); // EPIPE once the child is gone
      return child;
    },
    stop(child) {
      child.stdin?.end();
    },
    forceKill(child) {
      const fallback = (): void => void child.kill();
      if (child.pid === undefined) return fallback();
      killTree(child.pid).then((ok) => (ok ? undefined : fallback()), fallback);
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
