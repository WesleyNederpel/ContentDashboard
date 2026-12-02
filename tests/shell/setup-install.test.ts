import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { PassThrough, Readable } from 'node:stream';
import { join } from 'node:path';
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import type { ChildProcess } from 'node:child_process';
import {
  createClipRestarter,
  createInstallGuard,
  createLineThrottle,
  installIdleProbe,
  installSteps,
  runInstall,
  spawnRun,
  INSTALL_TIMEOUT_MS,
  type InstallDeps,
  type RunFn,
} from '../../shell/setup-install.ts';
import { PYTHON_DOWNLOAD_URL } from '../../shell/python.ts';
import type { downloadFile, HttpsGet } from '../../shell/download.ts';

const HOME = join('C:', 'Users', 'w');
const PY = 'C:\\P\\python.exe';
const TOOLS = join(HOME, '.cache', 'clipeditor', 'tools');

test('installSteps: packages with NVIDIA → one pip run step including nvidia-cublas-cu12', () => {
  assert.deepEqual(installSteps('packages', { python: PY, nvidia: true, home: HOME }), [
    { kind: 'run', file: PY, args: ['-m', 'pip', 'install', '--user', 'faster-whisper', 'yt-dlp', 'discord.py', 'nvidia-cublas-cu12'] },
  ]);
});

test('installSteps: packages without NVIDIA → no cuBLAS', () => {
  const [step] = installSteps('packages', { python: PY, nvidia: false, home: HOME });
  assert.deepEqual(step, { kind: 'run', file: PY, args: ['-m', 'pip', 'install', '--user', 'faster-whisper', 'yt-dlp', 'discord.py'] });
});

test('installSteps: python and ffmpeg → the exact non-interactive winget commands', () => {
  assert.deepEqual(installSteps('python', { nvidia: false, home: HOME }), [
    {
      kind: 'run',
      file: 'winget',
      args: ['install', '--id', 'Python.Python.3.12', '-e', '--scope', 'user', '--silent', '--accept-package-agreements', '--accept-source-agreements'],
    },
  ]);
  assert.deepEqual(installSteps('ffmpeg', { nvidia: false, home: HOME }), [
    { kind: 'run', file: 'winget', args: ['install', '--id', 'Gyan.FFmpeg', '-e', '--silent', '--accept-package-agreements', '--accept-source-agreements'] },
  ]);
});

test('installSteps: gpu, whisper, voice, chat, tunnel', () => {
  const ctx = { python: PY, nvidia: true, home: HOME };
  assert.deepEqual(installSteps('gpu', ctx), [{ kind: 'run', file: PY, args: ['-m', 'pip', 'install', '--user', 'nvidia-cublas-cu12'] }]);
  assert.deepEqual(installSteps('whisper', ctx), [
    { kind: 'run', file: PY, args: ['-c', "from faster_whisper import download_model; download_model('large-v3'); download_model('large-v3-turbo')"] },
  ]);
  assert.deepEqual(installSteps('voice', ctx), [
    {
      kind: 'download',
      url: 'https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx',
      to: join(HOME, '.cache', 'clipeditor', 'models', 'voxceleb_resnet34_LM.onnx'),
      size: 26_530_309,
    },
  ]);
  assert.deepEqual(installSteps('tunnel', ctx), [
    {
      kind: 'download',
      url: 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe',
      to: join(TOOLS, 'cloudflared.exe'),
    },
  ]);
  const [chat] = installSteps('chat', ctx);
  assert.equal(chat!.kind, 'githubAsset');
  if (chat!.kind !== 'githubAsset') return;
  assert.equal(chat.api, 'https://api.github.com/repos/lay295/TwitchDownloader/releases/latest');
  assert.equal(chat.to, join(TOOLS, 'TwitchDownloaderCLI.exe'));
  assert.equal(chat.unzip, 'TwitchDownloaderCLI.exe');
  assert.ok(chat.pattern.test('TwitchDownloaderCLI-1.55.7-Windows-x64.zip'));
  assert.ok(!chat.pattern.test('TwitchDownloaderCLI-1.55.7-Linux-x64.zip'));
  assert.ok(!chat.pattern.test('TwitchDownloaderGUI-1.55.7-Windows-x64.zip'));
});

const noDownload = (async () => {
  throw new Error('no download expected');
}) as unknown as typeof downloadFile;
const noGet: HttpsGet = async () => {
  throw new Error('no get expected');
};

function deps(over: Partial<InstallDeps> = {}): InstallDeps & { lines: string[]; runs: string[] } {
  const lines: string[] = [];
  const runs: string[] = [];
  const run: RunFn = async (file, args, onLine) => {
    runs.push([file, ...args].join(' '));
    onLine('working');
    return { code: 0 };
  };
  return {
    lines,
    runs,
    run,
    download: noDownload,
    get: noGet,
    clipBusy: async () => false,
    onLine: (l) => lines.push(l),
    ctx: { python: PY, nvidia: false, home: HOME },
    ...over,
  };
}

test('runInstall: python with winget missing (ENOENT) → winget is not available + the manual URL', async () => {
  const d = deps({
    run: async () => {
      throw Object.assign(new Error('spawn winget ENOENT'), { code: 'ENOENT' });
    },
  });
  assert.deepEqual(await runInstall('python', d), { ok: false, error: 'winget is not available', manualUrl: PYTHON_DOWNLOAD_URL });
});

test('runInstall: ffmpeg winget failing with an exit code → error with the ffmpeg manual URL', async () => {
  const d = deps({ run: async () => ({ code: 1 }) });
  const r = await runInstall('ffmpeg', d);
  assert.equal(r.ok, false);
  if (r.ok) return;
  assert.match(r.error, /exit code 1/);
  assert.equal(r.manualUrl, 'https://www.gyan.dev/ffmpeg/builds/');
});

test('runInstall: winget already installed (0x8A15002B, 0x8A150061 as int32) counts as success', async () => {
  assert.equal(0x8a15002b | 0, -1978335189);
  assert.equal(0x8a150061 | 0, -1978335135);
  // Node reports winget's exit code unsigned (2316632107 = 0x8A15002B); both forms must match.
  for (const code of [2316632107, 2316632161, -1978335189, -1978335135]) {
    assert.deepEqual(await runInstall('python', deps({ run: async () => ({ code }) })), { ok: true, restartClip: true }, String(code));
    assert.deepEqual(await runInstall('ffmpeg', deps({ run: async () => ({ code }) })), { ok: true, restartClip: true }, String(code));
  }
  const pip = await runInstall('packages', deps({ run: async () => ({ code: 2316632107 }) }));
  assert.equal(pip.ok, false, 'only winget steps get the already-installed codes');
});

test('runInstall: packages while the clip engine is busy → waits, nothing run', async () => {
  const d = deps({ clipBusy: async () => true });
  assert.deepEqual(await runInstall('packages', d), { ok: false, error: 'waits for the clip job to finish' });
  assert.deepEqual(d.runs, []);
});

test('runInstall: python, ffmpeg, gpu and whisper also wait for the clip job; voice does not', async () => {
  for (const id of ['python', 'ffmpeg', 'gpu', 'whisper'] as const) {
    const d = deps({ clipBusy: async () => true, ctx: { python: PY, nvidia: true, home: HOME } });
    assert.equal((await runInstall(id, d)).ok, false, id);
    assert.deepEqual(d.runs, [], id);
  }
  let downloaded = false;
  const download = (async () => {
    downloaded = true;
  }) as unknown as typeof downloadFile;
  assert.deepEqual(await runInstall('voice', deps({ clipBusy: async () => true, download })), { ok: true, restartClip: false });
  assert.equal(downloaded, true);
});

test('runInstall: success for ffmpeg → restartClip true, output lines reach onLine', async () => {
  const d = deps();
  assert.deepEqual(await runInstall('ffmpeg', d), { ok: true, restartClip: true });
  assert.deepEqual(d.lines, ['working']);
  assert.equal(d.runs.length, 1);
});

test('runInstall: run steps get the 15 minute timeout', async () => {
  let ms = 0;
  await runInstall('packages', deps({ run: async (_f, _a, _l, t) => ((ms = t), { code: 0 }) }));
  assert.equal(ms, 900_000);
  assert.equal(INSTALL_TIMEOUT_MS, 900_000);
});

test('runInstall: a step past 15 minutes → timed out, the last output line still reached onLine', async () => {
  const d = deps({
    run: async (_f, _a, onLine) => {
      onLine('Downloading 50%');
      throw Object.assign(new Error('timed out'), { code: 'ETIMEDOUT' });
    },
  });
  assert.deepEqual(await runInstall('whisper', d), { ok: false, error: 'timed out' });
  assert.deepEqual(d.lines, ['Downloading 50%']);
});

test('runInstall: a Python step without Python → needs Python 3.12 first', async () => {
  const d = deps({ ctx: { nvidia: false, home: HOME } });
  assert.deepEqual(await runInstall('packages', d), { ok: false, error: 'needs Python 3.12 first' });
  assert.deepEqual(d.runs, []);
});

test('runInstall: voice downloads with the exact size, restartClip false; a download error is returned', async () => {
  const seen: Array<{ url: string; to: string; size?: number }> = [];
  const download = (async (url: string, to: string, opts: { size?: number; onProgress?(d: number, t: number | null): void }) => {
    seen.push({ url, to, ...(opts.size !== undefined ? { size: opts.size } : {}) });
    opts.onProgress?.(13_265_154, 26_530_309);
  }) as unknown as typeof downloadFile;
  const d = deps({ download });
  assert.deepEqual(await runInstall('voice', d), { ok: true, restartClip: false });
  assert.equal(seen[0]!.size, 26_530_309);
  assert.ok(d.lines.some((l) => /^Downloading \d+%$/.test(l)));
  const failing = (async () => {
    throw new Error('wrong size');
  }) as unknown as typeof downloadFile;
  assert.deepEqual(await runInstall('tunnel', deps({ download: failing })), { ok: false, error: 'wrong size' });
});

test('runInstall: chat picks the Windows CLI asset, unzips with tar and moves the exe into tools', async () => {
  const home = mkdtempSync(join(tmpdir(), 'setup-chat-'));
  try {
    const tools = join(home, '.cache', 'clipeditor', 'tools');
    const assetUrl = 'https://github.com/lay295/TwitchDownloader/releases/download/1.55.7/TwitchDownloaderCLI-1.55.7-Windows-x64.zip';
    const release = {
      assets: [
        { name: 'TwitchDownloaderGUI-1.55.7-Windows-x64.zip', browser_download_url: 'https://github.com/gui.zip' },
        { name: 'TwitchDownloaderCLI-1.55.7-Linux-x64.zip', browser_download_url: 'https://github.com/linux.zip' },
        { name: 'TwitchDownloaderCLI-1.55.7-Windows-x64.zip', browser_download_url: assetUrl },
      ],
    };
    const get: HttpsGet = async (url, headers) => {
      assert.equal(url, 'https://api.github.com/repos/lay295/TwitchDownloader/releases/latest');
      assert.equal(headers['Accept'], 'application/vnd.github+json');
      return { statusCode: 200, headers: {}, body: Readable.from([Buffer.from(JSON.stringify(release))]) };
    };
    let downloadedUrl = '';
    const download = (async (url: string, to: string) => {
      downloadedUrl = url;
      writeFileSync(to, 'zip');
    }) as unknown as typeof downloadFile;
    const runs: string[][] = [];
    const run: RunFn = async (file, args) => {
      runs.push([file, ...args]);
      const dir = args[args.indexOf('-C') + 1]!;
      mkdirSync(dir, { recursive: true });
      writeFileSync(join(dir, 'TwitchDownloaderCLI.exe'), 'exe');
      return { code: 0 };
    };
    const r = await runInstall('chat', deps({ get, download, run, ctx: { nvidia: false, home } }));
    assert.deepEqual(r, { ok: true, restartClip: false });
    assert.equal(downloadedUrl, assetUrl);
    assert.match(runs[0]![0]!, /tar(\.exe)?$/);
    assert.deepEqual(runs[0]!.slice(1, 2), ['-xf']);
    assert.equal(runs[0]!.at(-1), 'TwitchDownloaderCLI.exe');
    assert.equal(readFileSync(join(tools, 'TwitchDownloaderCLI.exe'), 'utf8'), 'exe');
    assert.deepEqual(
      readdirSync(tools),
      ['TwitchDownloaderCLI.exe'],
      'the temp zip and folder are cleaned up',
    );
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

test('runInstall: chat refuses an asset URL off the allowlist', async () => {
  const release = { assets: [{ name: 'TwitchDownloaderCLI-1.55.7-Windows-x64.zip', browser_download_url: 'https://evil.example/x.zip' }] };
  const get: HttpsGet = async () => ({ statusCode: 200, headers: {}, body: Readable.from([Buffer.from(JSON.stringify(release))]) });
  const r = await runInstall('chat', deps({ get }));
  assert.equal(r.ok, false);
  if (!r.ok) assert.match(r.error, /refused url/);
});

test('runInstall: chat with no matching asset → error', async () => {
  const get: HttpsGet = async () => ({ statusCode: 200, headers: {}, body: Readable.from([Buffer.from('{"assets":[]}')]) });
  const r = await runInstall('chat', deps({ get }));
  assert.deepEqual(r, { ok: false, error: 'no Windows download in the latest release' });
});

test('createInstallGuard: a second install while one runs → another install is running', async () => {
  const guard = createInstallGuard();
  let release!: () => void;
  const first = guard.run(() => new Promise((res) => (release = () => res({ ok: true, restartClip: false }))));
  assert.deepEqual(await guard.run(async () => ({ ok: true, restartClip: false })), { ok: false, error: 'another install is running' });
  release();
  assert.deepEqual(await first, { ok: true, restartClip: false });
  assert.deepEqual(await guard.run(async () => ({ ok: true, restartClip: true })), { ok: true, restartClip: true }, 'free again after');
  await assert.rejects(guard.run(async () => Promise.reject(new Error('x'))));
  assert.deepEqual(await guard.run(async () => ({ ok: true, restartClip: false })), { ok: true, restartClip: false }, 'free after a throw');
});

/** A fake child process with piped stdout/stderr. */
type FakeChild = ChildProcess & { killed_: boolean; stdout: PassThrough; stderr: PassThrough };
function fakeChild(): FakeChild {
  const child = new EventEmitter() as FakeChild;
  Object.assign(child, { stdout: new PassThrough(), stderr: new PassThrough(), killed_: false, pid: 42 });
  child.kill = () => ((child.killed_ = true), true);
  return child;
}

test('spawnRun: lines from stdout and stderr (CR or LF) reach onLine, the exit code is returned', async () => {
  const child = fakeChild();
  const run = spawnRun({ spawn: (() => child) as never, setTimer: () => 0, clearTimer: () => {} });
  const lines: string[] = [];
  const p = run('winget', ['install'], (l) => lines.push(l), INSTALL_TIMEOUT_MS);
  child.stdout!.write('Found Python\r\n  -  \r');
  child.stderr!.write('50%\rdone');
  await new Promise((r) => setImmediate(r));
  child.emit('close', 0);
  assert.deepEqual(await p, { code: 0 });
  assert.deepEqual(lines, ['Found Python', '50%', 'done']);
});

test('spawnRun: a spawn error (ENOENT) rejects with it', async () => {
  const child = fakeChild();
  const run = spawnRun({ spawn: (() => child) as never, setTimer: () => 0, clearTimer: () => {} });
  const p = run('winget', [], () => {}, INSTALL_TIMEOUT_MS);
  child.emit('error', Object.assign(new Error('spawn winget ENOENT'), { code: 'ENOENT' }));
  await assert.rejects(p, (e: NodeJS.ErrnoException) => e.code === 'ENOENT');
});

test('spawnRun: past the timeout the child is killed and the run rejects ETIMEDOUT; the last line reached onLine', async () => {
  const child = fakeChild();
  let fire!: () => void;
  let ms = 0;
  const treeKilled: number[] = [];
  const run = spawnRun({
    spawn: (() => child) as never,
    setTimer: (fn, t) => ((fire = fn), (ms = t), 1),
    clearTimer: () => {},
    killTree: (pid) => void treeKilled.push(pid),
  });
  const lines: string[] = [];
  const p = run('python', ['-c', 'x'], (l) => lines.push(l), INSTALL_TIMEOUT_MS);
  child.stdout!.write('Downloading model.bin');
  await new Promise((r) => setImmediate(r));
  fire();
  await assert.rejects(p, (e: NodeJS.ErrnoException) => e.code === 'ETIMEDOUT');
  assert.deepEqual(treeKilled, [42], 'the whole process tree is killed by pid');
  assert.equal(child.killed_, false, 'not just the direct child');
  assert.equal(ms, INSTALL_TIMEOUT_MS);
  assert.deepEqual(lines, ['Downloading model.bin']);
});

/** A clip restarter with a scripted probe and a manual timer. */
function restarter(busyAnswers: boolean[]) {
  const timers: Array<{ fn: () => void; ms: number; cleared: boolean }> = [];
  let restarts = 0;
  let probes = 0;
  const r = createClipRestarter({
    clipIdle: async () => ({ busy: busyAnswers[Math.min(probes++, busyAnswers.length - 1)]! }),
    restart: () => void restarts++,
    setTimer: (fn, ms) => (timers.push({ fn, ms, cleared: false }), timers.length - 1),
    clearTimer: (h) => void (timers[h as number]!.cleared = true),
  });
  const fire = async () => {
    const t = timers.find((x) => !x.cleared);
    assert.ok(t, 'a timer is pending');
    t.cleared = true;
    t.fn();
    await new Promise((res) => setImmediate(res));
  };
  return { r, timers, fire, restarts: () => restarts, probes: () => probes };
}

test('createClipRestarter: idle → restarts at once, no timer', async () => {
  const t = restarter([false]);
  await t.r.request();
  assert.equal(t.restarts(), 1);
  assert.equal(t.timers.length, 0);
});

test('createClipRestarter: busy → no restart, re-checked every 30 s, then exactly one restart when idle', async () => {
  const t = restarter([true, true, false]);
  await t.r.request();
  assert.equal(t.restarts(), 0);
  assert.equal(t.timers.length, 1);
  assert.equal(t.timers[0]!.ms, 30_000);
  await t.fire();
  assert.equal(t.restarts(), 0, 'still busy');
  assert.equal(t.timers.length, 2);
  await t.fire();
  assert.equal(t.restarts(), 1);
  assert.equal(t.timers.filter((x) => !x.cleared).length, 0, 'no timer left after the restart');
});

test('createClipRestarter: a second request while one waits stacks no timer and restarts once', async () => {
  const t = restarter([true, false]);
  await t.r.request();
  await t.r.request();
  assert.equal(t.timers.length, 1, 'one timer only');
  assert.equal(t.probes(), 1, 'the waiting request is not probed again');
  await t.fire();
  assert.equal(t.restarts(), 1);
  await t.r.request();
  assert.equal(t.restarts(), 2, 'a later install restarts again');
});

test('createClipRestarter: a failing probe counts as busy', async () => {
  let restarts = 0;
  const timers: Array<() => void> = [];
  const r = createClipRestarter({
    clipIdle: async () => {
      throw new Error('down');
    },
    restart: () => void restarts++,
    setTimer: (fn) => timers.push(fn),
    clearTimer: () => {},
  });
  await r.request();
  assert.equal(restarts, 0);
  assert.equal(timers.length, 1);
});

test('installIdleProbe: busy with reason setup install while an install runs, idle before and after', async () => {
  const guard = createInstallGuard();
  const probe = installIdleProbe(guard);
  assert.deepEqual(await probe(), { busy: false });
  let release!: () => void;
  const running = guard.run(() => new Promise((res) => (release = () => res({ ok: true, restartClip: false }))));
  assert.deepEqual(await probe(), { busy: true, reason: 'setup install' });
  release();
  await running;
  assert.deepEqual(await probe(), { busy: false });
  await assert.rejects(guard.run(async () => Promise.reject(new Error('x'))));
  assert.deepEqual(await probe(), { busy: false }, 'idle after a throw');
});

/** A fake clock: timers fire when the time is advanced past them. */
function fakeClock() {
  let t = 0;
  let timers: Array<{ at: number; fn: () => void; id: number }> = [];
  let next = 1;
  return {
    now: () => t,
    setTimer: (fn: () => void, ms: number) => {
      const id = next++;
      timers.push({ at: t + ms, fn, id });
      return id;
    },
    clearTimer: (h: unknown) => {
      timers = timers.filter((x) => x.id !== h);
    },
    advance(ms: number) {
      t += ms;
      for (;;) {
        const due = timers.filter((x) => x.at <= t).sort((a, b) => a.at - b.at)[0];
        if (!due) return;
        timers = timers.filter((x) => x !== due);
        due.fn();
      }
    },
    pending: () => timers.length,
  };
}

test('createLineThrottle: at most one line per 250 ms, the latest one, and flush sends the last line', () => {
  const clock = fakeClock();
  const sent: string[] = [];
  const th = createLineThrottle((l) => sent.push(l), clock);
  th.push('a');
  assert.deepEqual(sent, ['a'], 'the first line goes at once');
  for (let i = 0; i < 1000; i++) th.push(`p${i}`); // a CR-refreshed progress bar, all within the same moment
  assert.deepEqual(sent, ['a']);
  clock.advance(249);
  assert.deepEqual(sent, ['a']);
  clock.advance(1);
  assert.deepEqual(sent, ['a', 'p999'], 'the latest line after 250 ms');
  clock.advance(1000);
  assert.deepEqual(sent, ['a', 'p999'], 'nothing new, nothing sent');
  th.push('b');
  assert.deepEqual(sent, ['a', 'p999', 'b'], 'a line after a quiet spell goes at once');
  clock.advance(10);
  th.push('c');
  th.push('done');
  th.flush();
  assert.deepEqual(sent, ['a', 'p999', 'b', 'done'], 'flush sends the final line right away');
  assert.equal(clock.pending(), 0, 'flush cancels the timer');
  clock.advance(1000);
  assert.deepEqual(sent, ['a', 'p999', 'b', 'done'], 'nothing twice');
  th.flush();
  assert.equal(sent.length, 4, 'a flush with nothing waiting sends nothing');
});
