import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readdirSync, realpathSync, rmSync, writeFileSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'));

/** The Python 3.12 command this machine has, as [file, ...args]; null when none. */
const py312 = ((): string[] | null => {
  if (process.platform !== 'win32') return null;
  for (const c of [['py', '-3.12'], ['python']]) {
    try {
      execFileSync(c[0], [...c.slice(1), '-c', 'import sys; sys.exit(0 if sys.version_info[:2]==(3,12) else 1)'], { stdio: 'ignore' });
      return c;
    } catch {
      // next
    }
  }
  return null;
})();
const skip = py312 ? false : 'needs Windows and Python 3.12';

const SHOW =
  'import json, os, sys\nprint(json.dumps({"argv": sys.argv[1:], "file": __file__, "data": os.environ.get("CLIPEDITOR_DATA"), "unbuf": os.environ.get("PYTHONUNBUFFERED"), "nobc": os.environ.get("PYTHONDONTWRITEBYTECODE"), "flag": sys.dont_write_bytecode, "path0": sys.path[0]}))\n';

function layout(settings: string | null) {
  // the long path: a CI runner's temp is an 8.3 short name (RUNNER~1) and ce.py resolves its own path
  const dir = realpathSync.native(mkdtempSync(join(tmpdir(), 'cepy-')));
  mkdirSync(join(dir, 'tools'));
  const scripts = join(dir, 'engines', 'clip', 'scripts');
  mkdirSync(scripts, { recursive: true });
  copyFileSync(join(root, 'tools', 'ce.py'), join(dir, 'tools', 'ce.py'));
  copyFileSync(join(root, 'tools', 'ce.cmd'), join(dir, 'tools', 'ce.cmd'));
  writeFileSync(join(scripts, 'show.py'), SHOW);
  const appdata = join(dir, 'appdata');
  mkdirSync(join(appdata, pkg.productName), { recursive: true });
  if (settings !== null) writeFileSync(join(appdata, pkg.productName, 'settings.json'), settings);
  const env = (extra: Record<string, string> = {}) => {
    const e: Record<string, string | undefined> = { ...process.env, APPDATA: appdata, LOCALAPPDATA: join(dir, 'local'), ...extra };
    if (!('CLIPEDITOR_DATA' in extra)) delete e.CLIPEDITOR_DATA;
    return e as NodeJS.ProcessEnv;
  };
  const run = (args: string[], extra: Record<string, string> = {}) =>
    spawnSync(py312![0], [...py312!.slice(1), join(dir, 'tools', 'ce.py'), ...args], { env: env(extra), encoding: 'utf8', timeout: 60000 });
  return { dir, scripts, env, run, cleanup: () => rmSync(dir, { recursive: true, force: true }) };
}
const lastJson = (s: string) => JSON.parse(s.trim().split(/\r?\n/).at(-1)!);
const killTree = (pid: number | undefined) => {
  if (pid) spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { stdio: 'ignore' });
};

test('ce.py sets CLIPEDITOR_DATA from settings.json, ignores an inherited one, and sets the python env', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\Clip Editor' }));
  try {
    const r = l.run(['show.py', 'one', 'two words'], { CLIPEDITOR_DATA: 'C:\\inherited\\live' });
    assert.equal(r.status, 0, r.stderr + r.stdout);
    const o = lastJson(r.stdout);
    assert.equal(o.data, 'D:\\Clip Editor');
    assert.deepEqual(o.argv, ['one', 'two words']);
    assert.equal(o.unbuf, '1');
    assert.equal(o.nobc, '1');
    assert.equal(o.flag, true, 'sys.dont_write_bytecode (sys.flags only reflects -B or the env at startup)');
    assert.equal(o.path0, l.scripts);
  } finally {
    l.cleanup();
  }
});

test('ce.py reads a BOM settings file', { skip }, () => {
  const l = layout('\ufeff' + JSON.stringify({ clipData: 'D:\\\u00e9' }));
  try {
    const r = l.run(['show.py']);
    assert.equal(r.status, 0, r.stderr);
    assert.equal(lastJson(r.stdout).data, 'D:\\\u00e9');
  } finally {
    l.cleanup();
  }
});

test('ce.py refuses without clipData (missing, empty, broken file), even with an inherited CLIPEDITOR_DATA', { skip }, () => {
  for (const s of [null, '{}', '{"clipData":""}', '{broken']) {
    const l = layout(s);
    try {
      const r = l.run(['show.py'], { CLIPEDITOR_DATA: 'C:\\inherited\\live' });
      assert.equal(r.status, 2, r.stderr + r.stdout);
      assert.match(r.stderr, /clipData/);
      assert.equal(r.stderr.trim().split(/\r?\n/).length, 1);
      assert.doesNotMatch(r.stdout, /argv/);
    } finally {
      l.cleanup();
    }
  }
});

test('ce.py accepts a script name without .py', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    const r = l.run(['show', 'x']);
    assert.equal(r.status, 0, r.stderr);
    assert.deepEqual(lastJson(r.stdout).argv, ['x']);
  } finally {
    l.cleanup();
  }
});

test('ce.py refuses paths and .. in the script name, and unknown scripts', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    writeFileSync(join(l.dir, 'engines', 'clip', 'x.py'), SHOW);
    for (const name of ['..\\x.py', '../x.py', '..', 'sub\\show.py', join(l.scripts, 'show.py'), 'nope.py']) {
      const r = l.run([name]);
      assert.equal(r.status, 2, name);
      assert.doesNotMatch(r.stdout, /argv/, name);
    }
    assert.equal(l.run([]).status, 2);
  } finally {
    l.cleanup();
  }
});

test('ce.py passes the script exit code through', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    writeFileSync(join(l.scripts, 'fail.py'), 'import sys\nsys.exit(7)\n');
    assert.equal(l.run(['fail.py']).status, 7);
  } finally {
    l.cleanup();
  }
});

test('ce.py leaves = , ; and spaces in arguments untouched', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    const r = l.run(['show.py', '--x=1', 'a,b;c', 'r s']);
    assert.deepEqual(lastJson(r.stdout).argv, ['--x=1', 'a,b;c', 'r s']);
  } finally {
    l.cleanup();
  }
});

test('ce.py runs the script with __file__ = the engine script path', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    const r = l.run(['show.py']);
    assert.equal(lastJson(r.stdout).file.toLowerCase(), join(l.scripts, 'show.py').toLowerCase());
  } finally {
    l.cleanup();
  }
});

test('ce.py writes no __pycache__ under the code dir, even for imported modules', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    writeFileSync(join(l.scripts, 'helper.py'), 'X = 1\n');
    writeFileSync(join(l.scripts, 'imp.py'), 'import helper\nprint(helper.X)\n');
    const r = l.run(['imp.py']);
    assert.equal(r.status, 0, r.stderr);
    const all = readdirSync(join(l.dir, 'engines'), { recursive: true }).map(String);
    assert.ok(!all.some((p) => p.includes('__pycache__')));
  } finally {
    l.cleanup();
  }
});

test('ce.py refuses a Python that is not 3.12 with one line', { skip }, () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  try {
    const cePath = join(l.dir, 'tools', 'ce.py');
    const wrap = join(l.dir, 'wrap.py');
    writeFileSync(
      wrap,
      "import sys, runpy\nsys.version_info = (3, 11, 9, 'final', 0)\nsys.argv = [" + JSON.stringify(cePath) + ", 'show.py']\nrunpy.run_path(sys.argv[0], run_name='__main__')\n",
    );
    const r = spawnSync(py312![0], [...py312!.slice(1), wrap], { env: l.env(), encoding: 'utf8', timeout: 60000 });
    assert.equal(r.status, 2, r.stderr);
    assert.match(r.stderr, /3\.12/);
    assert.doesNotMatch(r.stdout, /argv/);
  } finally {
    l.cleanup();
  }
});

function firstLineBeforeExit(command: string, args: string[], env: NodeJS.ProcessEnv) {
  const child = spawn(command, args, { env, stdio: ['ignore', 'pipe', 'pipe'] });
  const done = new Promise<void>((res, rej) => {
    let buf = '';
    child.stdout.on('data', (d) => {
      buf += d;
      if (buf.includes('first')) res();
    });
    child.on('exit', () => rej(new Error('exited before the first line arrived: ' + buf)));
    setTimeout(() => rej(new Error('timeout')), 6000);
  });
  return { child, done };
}

test('ce.py output is line-by-line when piped with python -u: the first line arrives before the script ends', { skip }, async () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  writeFileSync(join(l.scripts, 'slow.py'), 'import time\nprint("first")\ntime.sleep(8)\nprint("second")\n');
  const { child, done } = firstLineBeforeExit(py312![0], [...py312!.slice(1), '-u', join(l.dir, 'tools', 'ce.py'), 'slow.py'], l.env());
  try {
    await done;
  } finally {
    killTree(child.pid);
    l.cleanup();
  }
});

test('ce.py runs the script in its own process: killing that process leaves no script behind', { skip }, async () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  const pidFile = join(l.dir, 'pid.txt');
  writeFileSync(join(l.scripts, 'pid.py'), 'import os, time\nopen(' + JSON.stringify(pidFile) + ", 'w').write(str(os.getpid()))\ntime.sleep(60)\n");
  const child = spawn(py312![0], [...py312!.slice(1), join(l.dir, 'tools', 'ce.py'), 'pid.py'], { env: l.env(), stdio: 'ignore' });
  try {
    for (let i = 0; i < 80 && !existsSync(pidFile); i++) await new Promise((r) => setTimeout(r, 100));
    assert.ok(existsSync(pidFile));
    const scriptPid = Number(readFileSync(pidFile, 'utf8'));
    // Kill only the process we started (no /T): the script must die with it, so it must be that process (or the py launcher's direct python).
    child.kill();
    // Poll (up to 10 s): a slow runner can take over 1 s to tear the process down (Release #9 failed on a fixed 1 s wait).
    const isAlive = () => spawnSync('tasklist', ['/FI', 'PID eq ' + scriptPid, '/NH'], { encoding: 'utf8' }).stdout.includes(String(scriptPid));
    let alive = isAlive();
    for (let i = 0; i < 50 && alive; i++) {
      await new Promise((r) => setTimeout(r, 200));
      alive = isAlive();
    }
    killTree(scriptPid);
    assert.ok(!alive, 'script process is gone');
  } finally {
    killTree(child.pid);
    l.cleanup();
  }
});

test('ce.cmd output arrives line-by-line when piped (PYTHONUNBUFFERED)', { skip }, async () => {
  const l = layout(JSON.stringify({ clipData: 'D:\\C' }));
  writeFileSync(join(l.scripts, 'slow.py'), 'import time\nprint("first")\ntime.sleep(8)\nprint("second")\n');
  const { child, done } = firstLineBeforeExit('cmd.exe', ['/d', '/c', join(l.dir, 'tools', 'ce.cmd'), 'slow.py'], l.env());
  try {
    await done;
  } finally {
    killTree(child.pid);
    l.cleanup();
  }
});

test('ce.cmd stays CRLF', () => {
  const b = readFileSync(join(root, 'tools', 'ce.cmd'), 'utf8');
  assert.ok(!/[^\r]\n/.test(b));
});
