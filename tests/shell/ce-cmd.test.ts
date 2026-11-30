import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'));

const hasPython = ((): boolean => {
  if (process.platform !== 'win32') return false;
  for (const [f, a] of [
    ['py', ['-3.12']],
    ['python', []],
  ] as const) {
    try {
      execFileSync(f, [...a, '-c', 'pass'], { stdio: 'ignore' });
      return true;
    } catch {
      // next
    }
  }
  return false;
})();
const skip = hasPython ? false : 'needs Windows and a Python';

/** An installed layout in a temp dir: tools/ce.cmd + engines/clip/scripts/show.py, and a fake %APPDATA% with settings.json. */
function layout(settings: string | null) {
  const dir = mkdtempSync(join(tmpdir(), 'ce-'));
  mkdirSync(join(dir, 'tools'));
  mkdirSync(join(dir, 'engines', 'clip', 'scripts'), { recursive: true });
  copyFileSync(join(root, 'tools', 'ce.cmd'), join(dir, 'tools', 'ce.cmd'));
  writeFileSync(
    join(dir, 'engines', 'clip', 'scripts', 'show.py'),
    'import json, os, sys\nprint(json.dumps({"argv": sys.argv[1:], "data": os.environ.get("CLIPEDITOR_DATA"), "cache": os.environ.get("PYTHONPYCACHEPREFIX"), "flag": sys.flags.dont_write_bytecode}))\n',
  );
  const appdata = join(dir, 'appdata');
  mkdirSync(join(appdata, pkg.productName), { recursive: true });
  if (settings !== null) writeFileSync(join(appdata, pkg.productName, 'settings.json'), settings);
  const run = (args: string[]) => {
    const env: Record<string, string | undefined> = { ...process.env, APPDATA: appdata, LOCALAPPDATA: join(dir, 'local') };
    delete env.CLIPEDITOR_DATA;
    return spawnSync('cmd.exe', ['/d', '/c', join(dir, 'tools', 'ce.cmd'), ...args], { env: env as NodeJS.ProcessEnv, encoding: 'utf8' });
  };
  return { dir, run, cleanup: () => rmSync(dir, { recursive: true, force: true }) };
}

const lastJson = (stdout: string) => JSON.parse(stdout.trim().split(/\r?\n/).at(-1)!);

test('ce runs a script of the installed engine with CLIPEDITOR_DATA from settings.json, python -B and the pycache prefix', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\Clip Editor' }));
  try {
    const r = l.run(['show.py', 'one', 'two words']);
    assert.equal(r.status, 0, r.stderr + r.stdout);
    const out = lastJson(r.stdout);
    assert.deepEqual(out.argv, ['one', 'two words']);
    assert.equal(out.data, 'D:\\Clip Editor');
    assert.equal(out.cache, join(l.dir, 'local', 'StreamApp', 'pycache'));
    assert.equal(out.flag, 1, 'python -B');
  } finally {
    l.cleanup();
  }
});

test('ce adds .py when the name has no extension', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    const r = l.run(['show', 'x']);
    assert.equal(r.status, 0, r.stderr + r.stdout);
    assert.deepEqual(lastJson(r.stdout).argv, ['x']);
  } finally {
    l.cleanup();
  }
});

test('ce without a clipData setting stops with a clear message instead of running on the wrong folder', { skip }, () => {
  for (const settings of [null, '{}', '{broken']) {
    const l = layout(settings);
    try {
      const r = l.run(['show.py']);
      assert.notEqual(r.status, 0);
      assert.match(r.stderr + r.stdout, /clipData/);
    } finally {
      l.cleanup();
    }
  }
});

test('ce without arguments prints usage', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    const r = l.run([]);
    assert.notEqual(r.status, 0);
    assert.match(r.stderr + r.stdout, /usage/i);
  } finally {
    l.cleanup();
  }
});

test('ce exits with the script exit code', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    writeFileSync(join(l.dir, 'engines', 'clip', 'scripts', 'fail.py'), 'import sys\nsys.exit(7)\n');
    assert.equal(l.run(['fail.py']).status, 7);
  } finally {
    l.cleanup();
  }
});
