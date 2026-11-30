import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import type { ChildProcess, SpawnOptions } from 'node:child_process';
import { join } from 'node:path';
import { findPython, clipCodeDir, clipEngineSpec, planClipEngine, CLIP_PORT, CLIP_IDENTITY_URL, type ExecFn } from '../../shell/python.ts';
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

function spec(opts: { killTree?: (pid: number) => Promise<boolean> } = {}) {
  const spawned: { file: string; args: readonly string[]; opts: SpawnOptions }[] = [];
  const child = fakeChild();
  const s = clipEngineSpec(packaged, 'C:\\Python312\\python.exe', {
    clipData: 'D:\\ClipEditor',
    localAppData: 'C:\\Users\\w\\AppData\\Local',
    baseEnv: { PATH: 'x', CLIPEDITOR_DATA: 'WRONG' },
    spawn: ((file: string, args: readonly string[], o: SpawnOptions) => {
      spawned.push({ file, args, opts: o });
      return child;
    }) as never,
    killTree: opts.killTree ?? (async () => true),
  });
  return { s, spawned, child };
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
  const { s, spawned, child } = spec();
  assert.equal(s.spawn(), child as unknown as ChildProcess);
  const [c] = spawned;
  assert.equal(c!.file, 'C:\\Python312\\python.exe');
  assert.deepEqual(c!.args, ['-B', join(clipCodeDir(packaged), 'scripts', 'dashboard.py'), '--engine']);
  const env = c!.opts.env as NodeJS.ProcessEnv;
  assert.equal(env.CLIPEDITOR_DATA, 'D:\\ClipEditor', 'from Settings, overriding the inherited value');
  assert.equal(env.PYTHONPYCACHEPREFIX, join('C:\\Users\\w\\AppData\\Local', 'StreamApp', 'pycache'));
  assert.equal(env.PATH, 'x');
  assert.deepEqual(c!.opts.stdio, ['pipe', 'ignore', 'ignore']);
  assert.equal(c!.opts.windowsHide, true);
});

test('graceful stop closes the child stdin (the engine stops on EOF), no signal, no kill', () => {
  const { s, child } = spec();
  s.stop!(child as unknown as ChildProcess);
  assert.equal(child.stdin.ended, 1);
  assert.equal(child.killed, 0);
});

const settle = () => new Promise((r) => setImmediate(r));

test('force stop is taskkill /PID <pid> /T /F; child.kill() only when that fails', async () => {
  const pids: number[] = [];
  const ok = spec({
    killTree: async (pid) => {
      pids.push(pid);
      return true;
    },
  });
  ok.s.forceKill!(ok.child as unknown as ChildProcess);
  await settle();
  assert.deepEqual(pids, [4242]);
  assert.equal(ok.child.killed, 0);

  const bad = spec({ killTree: async () => false });
  bad.s.forceKill!(bad.child as unknown as ChildProcess);
  await settle();
  assert.equal(bad.child.killed, 1);

  const throws = spec({
    killTree: async () => {
      throw new Error('no taskkill');
    },
  });
  throws.s.forceKill!(throws.child as unknown as ChildProcess);
  await settle();
  assert.equal(throws.child.killed, 1);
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
