import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import type { ChildProcess, SpawnOptions } from 'node:child_process';
import { join } from 'node:path';
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync, existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { findPython, clipCodeDir, clipEngineSpec, planClipEngine, taskkillArgs, CLIP_PORT, CLIP_IDENTITY_URL, type ExecFn } from '../../shell/python.ts';
import { startEngine, type EngineStatus } from '../../shell/engines.ts';
import type { AppPaths } from '../../shell/live-engine.ts';

const dev: AppPaths = { isPackaged: false, appPath: join('C:', 'dev', 'stream-app'), execPath: join('C:', 'electron', 'electron.exe') };
const packaged: AppPaths = {
  isPackaged: true,
  appPath: join('C:', 'Users', 'w', 'AppData', 'Local', 'Programs', 'app', 'resources', 'app.asar'),
  execPath: join('C:', 'Users', 'w', 'AppData', 'Local', 'Programs', 'app', 'Stream App.exe'),
};

/** A fake exec: `table` maps "file [-3.x]" to stdout; anything else throws like a program that is not there. */
const fakeExec =
  (table: Record<string, string>): ExecFn =>
  async (file, args) => {
    const key = [file, ...args.filter((a) => a.startsWith('-3'))].join(' ');
    if (key in table) return { stdout: table[key]! };
    throw Object.assign(new Error(`spawn ${file} ENOENT`), { code: 'ENOENT' });
  };
const out = (path: string, version: string) => `${path}\r\n${version}\r\n`;

test('findPython: py and python missing (stale PATH) → the user-scope Python312 path is probed and found', async () => {
  const lad = join('C:', 'Users', 'w', 'AppData', 'Local');
  const userPy = join(lad, 'Programs', 'Python', 'Python312', 'python.exe');
  const asked: string[] = [];
  const exec: ExecFn = async (file, args) => {
    asked.push(file);
    if (file === userPy && args[0] === '-c') return { stdout: out(userPy, '3.12.8') };
    throw Object.assign(new Error(`spawn ${file} ENOENT`), { code: 'ENOENT' });
  };
  assert.deepEqual(await findPython(exec, lad), { ok: true, path: userPy, version: '3.12.8' });
  assert.deepEqual(asked, ['py', 'python', userPy]);
});

test('findPython: the user-scope path is judged by what it really is (another version → wrong_version)', async () => {
  const lad = join('C:', 'L');
  const userPy = join(lad, 'Programs', 'Python', 'Python312', 'python.exe');
  assert.deepEqual(await findPython(fakeExec({ [userPy]: out(userPy, '3.13.1') }), lad), { ok: false, reason: 'wrong_version' });
});

test('findPython: py -3.12 answers: ok with its path and version', async () => {
  const r = await findPython(fakeExec({ 'py -3.12': out('C:\\Python312\\python.exe', '3.12.7') }));
  assert.deepEqual(r, { ok: true, path: 'C:\\Python312\\python.exe', version: '3.12.7' });
});

test('findPython: no py launcher, python is 3.12: ok', async () => {
  const r = await findPython(fakeExec({ python: out('C:\\P\\python.exe', '3.12.1') }));
  assert.deepEqual(r, { ok: true, path: 'C:\\P\\python.exe', version: '3.12.1' });
});

test('findPython: only 3.11 around: wrong_version', async () => {
  assert.deepEqual(await findPython(fakeExec({ python: out('C:\\P\\python.exe', '3.11.9') })), { ok: false, reason: 'wrong_version' });
});

test('findPython: 3.13 is not accepted either', async () => {
  assert.deepEqual(await findPython(fakeExec({ python: out('C:\\P\\python.exe', '3.13.0') })), { ok: false, reason: 'wrong_version' });
});

test('findPython: nothing runs: not_found', async () => {
  assert.deepEqual(await findPython(fakeExec({})), { ok: false, reason: 'not_found' });
});

test('findPython: the Microsoft Store stub (runs, prints nothing usable) is not_found', async () => {
  assert.deepEqual(await findPython(fakeExec({ python: '' })), { ok: false, reason: 'not_found' });
  assert.deepEqual(await findPython(fakeExec({ python: 'Python was not found; run without arguments to install from the Microsoft Store' })), { ok: false, reason: 'not_found' });
});

test('code dir: dev is the repo copy, packaged is resources/engines/clip (extraResources, outside the asar)', () => {
  assert.equal(clipCodeDir(dev), join(dev.appPath, 'engines', 'clip'));
  assert.equal(clipCodeDir(packaged), join('C:', 'Users', 'w', 'AppData', 'Local', 'Programs', 'app', 'resources', 'engines', 'clip'));
});

function fakeChild() {
  const c = new EventEmitter() as EventEmitter & {
    pid: number;
    stdin: { ended: number; end(): void; on(): void };
    killed: number;
    kill(): boolean;
  };
  c.pid = 4242;
  c.stdin = {
    ended: 0,
    end() {
      this.ended++;
    },
    on() {},
  };
  c.killed = 0;
  c.kill = () => {
    c.killed++;
    return true;
  };
  return c;
}

function spec(opts: { killPid?: (pid: number) => Promise<boolean>; localAppData?: string; onSpawn?: (o: SpawnOptions) => void } = {}) {
  const localAppData = opts.localAppData ?? mkdtempSync(join(tmpdir(), 'clipspec-'));
  const spawned: { file: string; args: readonly string[]; opts: SpawnOptions }[] = [];
  const child = fakeChild();
  const s = clipEngineSpec(packaged, 'C:\\Python312\\python.exe', {
    clipData: 'D:\\ClipEditor',
    localAppData,
    baseEnv: { PATH: 'x', CLIPEDITOR_DATA: 'WRONG' },
    spawn: ((file: string, args: readonly string[], o: SpawnOptions) => {
      spawned.push({ file, args, opts: o });
      opts.onSpawn?.(o); // the child writes to its inherited log handle while the shell still holds it open
      return child;
    }) as never,
    killPid: opts.killPid ?? (async () => true),
  });
  return { s, spawned, child, localAppData };
}

test('spec: the clip engine on 8765, and ours means /api/engine says so', () => {
  const { s } = spec();
  assert.equal(s.name, 'clip');
  assert.equal(s.port, 8765);
  assert.equal(CLIP_PORT, 8765);
  assert.equal(s.statusUrl, 'http://127.0.0.1:8765/api/engine');
  assert.equal(CLIP_IDENTITY_URL, s.statusUrl);
});

test('spawn: python -B dashboard.py --engine from the installed code, env from Settings, stdin pipe, hidden', () => {
  const { s, spawned, child, localAppData } = spec();
  assert.equal(s.spawn(), child as unknown as ChildProcess);
  const [c] = spawned;
  assert.equal(c!.file, 'C:\\Python312\\python.exe');
  assert.deepEqual(c!.args, ['-B', join(clipCodeDir(packaged), 'scripts', 'dashboard.py'), '--engine']);
  const env = c!.opts.env as NodeJS.ProcessEnv;
  assert.equal(env.CLIPEDITOR_DATA, 'D:\\ClipEditor', 'from Settings, overriding the inherited value');
  assert.equal(env.PYTHONPYCACHEPREFIX, join(localAppData, 'StreamApp', 'pycache'));
  assert.equal(env.PATH, 'x');
  const stdio = c!.opts.stdio as unknown[];
  assert.equal(stdio[0], 'pipe');
  assert.equal(typeof stdio[1], 'number', 'stdout goes to the engine log file, not away');
  assert.equal(stdio[2], stdio[1], 'stderr too');
  assert.equal(c!.opts.windowsHide, true);
});

test('graceful stop closes the child stdin (the engine stops on EOF), no signal, no kill', () => {
  const { s, child } = spec();
  s.stop!(child as unknown as ChildProcess);
  assert.equal(child.stdin.ended, 1);
  assert.equal(child.killed, 0);
});

const settle = () => new Promise((r) => setImmediate(r));

test('force stop kills only the engine pid (no /T: detached vod/fetch workers must survive); child.kill() when that fails', async () => {
  // Renders are aborted by the engine's graceful stop; a hung engine's leftover render is covered by reconcile_rendering.
  assert.deepEqual(taskkillArgs(4242), ['/PID', '4242', '/F']);
  const pids: number[] = [];
  const ok = spec({
    killPid: async (pid) => {
      pids.push(pid);
      return true;
    },
  });
  ok.s.forceKill!(ok.child as unknown as ChildProcess);
  await settle();
  assert.deepEqual(pids, [4242]);
  assert.equal(ok.child.killed, 0);

  const bad = spec({ killPid: async () => false });
  bad.s.forceKill!(bad.child as unknown as ChildProcess);
  await settle();
  assert.equal(bad.child.killed, 1);

  const throws = spec({
    killPid: async () => {
      throw new Error('no taskkill');
    },
  });
  throws.s.forceKill!(throws.child as unknown as ChildProcess);
  await settle();
  assert.equal(throws.child.killed, 1);
});

const logOf = (localAppData: string, name = 'clip-engine.log') => join(localAppData, 'StreamApp', 'logs', name);

const writeToLog = (text: string) => (o: SpawnOptions) => writeFileSync((o.stdio as number[])[1]!, text);

test('engine log: stdout and stderr go to StreamApp/logs/clip-engine.log under LOCALAPPDATA, appended per spawn', () => {
  const localAppData = mkdtempSync(join(tmpdir(), 'clipspec-'));
  spec({ localAppData, onSpawn: writeToLog('first run\n') }).s.spawn();
  spec({ localAppData, onSpawn: writeToLog('second run\n') }).s.spawn();
  assert.equal(readFileSync(logOf(localAppData), 'utf8'), 'first run\nsecond run\n');
});

test('engine log: over 5 MB it rotates to clip-engine.1.log before the next spawn', () => {
  const localAppData = mkdtempSync(join(tmpdir(), 'clipspec-'));
  mkdirSync(join(localAppData, 'StreamApp', 'logs'), { recursive: true });
  writeFileSync(logOf(localAppData), Buffer.alloc(5 * 1024 * 1024 + 1, 0x61));
  writeFileSync(logOf(localAppData, 'clip-engine.1.log'), 'older');
  spec({ localAppData, onSpawn: writeToLog('fresh\n') }).s.spawn();
  assert.equal(readFileSync(logOf(localAppData), 'utf8'), 'fresh\n');
  assert.equal(readFileSync(logOf(localAppData, 'clip-engine.1.log')).length, 5 * 1024 * 1024 + 1);
});

test('engine log: a log that cannot be opened does not stop the engine (stdio falls back to ignore)', () => {
  const root = mkdtempSync(join(tmpdir(), 'clipspec-'));
  mkdirSync(join(root, 'StreamApp'));
  writeFileSync(join(root, 'StreamApp', 'logs'), 'a file where the log folder should be');
  const { s, spawned } = spec({ localAppData: root });
  s.spawn();
  assert.deepEqual(spawned[0]!.opts.stdio, ['pipe', 'ignore', 'ignore']);
});

test('lastOutput: the last non-empty log line, at most 200 chars', () => {
  const { s, localAppData } = spec();
  assert.equal(s.lastOutput!(), undefined, 'no log yet');
  mkdirSync(join(localAppData, 'StreamApp', 'logs'), { recursive: true });
  writeFileSync(logOf(localAppData), 'old\nTraceback (most recent call last):\nImportError: no module named x\r\n\r\n  \n');
  assert.equal(s.lastOutput!(), 'ImportError: no module named x');
  writeFileSync(logOf(localAppData), 'y'.repeat(500) + '\n');
  assert.equal(s.lastOutput!()!.length, 200);
  rmSync(logOf(localAppData));
  assert.ok(!existsSync(logOf(localAppData)));
  assert.equal(s.lastOutput!(), undefined);
});

test('the clip spec names its own message for an engine of ours already on the port', () => {
  assert.match(spec().s.takenByUs ?? '', /clip engine/i);
});

test('plan: no clipData setting: off, "not configured", nothing is looked up or started', async () => {
  let looked = 0;
  for (const clipData of [undefined, '', '   ']) {
    const p = await planClipEngine({
      clipData,
      findPython: async () => {
        looked++;
        return { ok: true, path: 'p', version: '3.12.0' };
      },
    });
    assert.deepEqual(p, { start: false, status: { name: 'clip', state: 'off', reason: 'not configured' } });
  }
  assert.equal(looked, 0);
});

test('plan: Python missing or wrong: missing_runtime with a readable reason', async () => {
  const nf = await planClipEngine({ clipData: 'D:\\C', findPython: async () => ({ ok: false, reason: 'not_found' }) });
  assert.equal(nf.start, false);
  assert.ok(!nf.start);
  assert.equal(nf.status.state, 'missing_runtime');
  assert.match(nf.status.reason ?? '', /Python 3\.12 not found.*python\.org/);
  const wv = await planClipEngine({ clipData: 'D:\\C', findPython: async () => ({ ok: false, reason: 'wrong_version' }) });
  assert.ok(!wv.start);
  assert.equal(wv.status.state, 'missing_runtime');
  assert.match(wv.status.reason ?? '', /3\.12/);
});

test('plan: configured and Python found: start with the python path', async () => {
  const p = await planClipEngine({ clipData: 'D:\\C', findPython: async () => ({ ok: true, path: 'C:\\py\\python.exe', version: '3.12.4' }) });
  assert.deepEqual(p, { start: true, python: 'C:\\py\\python.exe', clipData: 'D:\\C' });
});

test('the live engine is unaffected: a missing clip runtime leaves the live engine running', async () => {
  const statuses = new Map<string, EngineStatus>();
  const plan = await planClipEngine({ clipData: 'D:\\C', findPython: async () => ({ ok: false, reason: 'not_found' }) });
  if (!plan.start) statuses.set('clip', plan.status);
  const children: EventEmitter[] = [];
  const live = startEngine(
    {
      name: 'live',
      port: 4790,
      statusUrl: 'x',
      spawn: () => {
        const c = new EventEmitter();
        children.push(c);
        return c as unknown as ChildProcess;
      },
    },
    {
      portOwner: async () => (children.length ? 'ours' : 'free'),
      now: () => 0,
      setTimer: (fn) => (setImmediate(fn), 0),
      clearTimer() {},
      log: { info() {}, warn() {}, error() {} },
      onChange: (s) => statuses.set(s.name, s),
    },
  );
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(statuses.get('clip')?.state, 'missing_runtime');
  assert.equal(live.status().state, 'running');
});
