import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { ChildProcess, ForkOptions } from 'node:child_process';
import { join } from 'node:path';
import { liveEngineSpec, liveEnginePaths, type AppPaths } from '../../shell/live-engine.ts';

const dev: AppPaths = { isPackaged: false, appPath: join('C:', 'dev', 'stream-app'), execPath: join('C:', 'electron', 'electron.exe') };
const packaged: AppPaths = {
  isPackaged: true,
  appPath: join('C:', 'Users', 'w', 'AppData', 'Local', 'Programs', 'app', 'resources', 'app.asar'),
  execPath: join('C:', 'Users', 'w', 'AppData', 'Local', 'Programs', 'app', 'Stream App.exe'),
};

test('dev paths point into out/engines/live of the repo', () => {
  const p = liveEnginePaths(dev);
  assert.equal(p.script, join(dev.appPath, 'out', 'engines', 'live', 'main.mjs'));
  assert.equal(p.webRoot, join(dev.appPath, 'out', 'engines', 'live', 'web'));
});

test('packaged paths point into app.asar.unpacked, never into the asar', () => {
  const p = liveEnginePaths(packaged);
  assert.equal(p.script, join(packaged.appPath + '.unpacked', 'out', 'engines', 'live', 'main.mjs'));
  assert.equal(p.webRoot, join(packaged.appPath + '.unpacked', 'out', 'engines', 'live', 'web'));
});

test('the spec identifies the live engine on port 4790', () => {
  const spec = liveEngineSpec(dev, (() => ({}) as ChildProcess) as never);
  assert.equal(spec.name, 'live');
  assert.equal(spec.port, 4790);
  assert.equal(spec.statusUrl, 'http://127.0.0.1:4790/api/status');
});

test('spawn forks the bundle with the app runtime as plain Node and an IPC channel', () => {
  const calls: { script: string; args: readonly string[]; opts: ForkOptions }[] = [];
  const fake = { pid: 1 } as ChildProcess;
  const spec = liveEngineSpec(packaged, ((script: string, args: readonly string[], opts: ForkOptions) => {
    calls.push({ script, args, opts });
    return fake;
  }) as never);
  assert.equal(spec.spawn(), fake);
  const [c] = calls;
  const p = liveEnginePaths(packaged);
  assert.equal(c.script, p.script);
  assert.equal(c.opts.execPath, packaged.execPath);
  const env = c.opts.env as NodeJS.ProcessEnv;
  assert.equal(env.ELECTRON_RUN_AS_NODE, '1');
  assert.equal(env.STREAM_CREDITS_WEB_ROOT, p.webRoot);
  assert.ok(Array.isArray(c.opts.stdio) && c.opts.stdio.includes('ipc'), 'stdio has an ipc channel');
  assert.equal(c.opts.windowsHide, true);
  assert.deepEqual(c.opts.execArgv, [], 'a dev --inspect must not leak into the engine');
});
