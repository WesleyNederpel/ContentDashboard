import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { checkSetup, whichOnPath, VOICE_MODEL_SIZE, type SetupDeps, type SetupItem } from '../../shell/setup-check.ts';
import { PYTHON_DOWNLOAD_URL, type ExecFn } from '../../shell/python.ts';

const HOME = join('C:', 'Users', 'w');
const LAD = join(HOME, 'AppData', 'Local');
const PY = 'C:\\Py312\\python.exe';
const TOOLS = join(HOME, '.cache', 'clipeditor', 'tools');
const VOICE = join(HOME, '.cache', 'clipeditor', 'models', 'voxceleb_resnet34_LM.onnx');
const hub = (root: string) => join(root, 'hub');
const LARGE = 'models--Systran--faster-whisper-large-v3';
const TURBO = 'models--mobiuslabsgmbh--faster-whisper-large-v3-turbo';

interface FakeOpts {
  python?: boolean;
  nvidia?: boolean;
  missingImports?: string[];
  files?: Record<string, number>; // path -> size
  dirs?: Record<string, string[]>; // path -> entries
  onPath?: Record<string, string>;
  hfHome?: string;
}

/** Everything installed (in the default places) unless an option says otherwise. */
function fake(o: FakeOpts = {}): SetupDeps & { calls: string[] } {
  const calls: string[] = [];
  const hfRoot = o.hfHome ?? join(HOME, '.cache', 'huggingface');
  const files: Record<string, number> = o.files ?? {
    [join(TOOLS, 'TwitchDownloaderCLI.exe')]: 1,
    [join(TOOLS, 'cloudflared.exe')]: 1,
    [VOICE]: VOICE_MODEL_SIZE,
    [join(hub(hfRoot), LARGE, 'snapshots', 'abc', 'model.bin')]: 1,
    [join(hub(hfRoot), TURBO, 'snapshots', 'def', 'model.bin')]: 1,
  };
  const dirs: Record<string, string[]> = o.dirs ?? {
    [join(hub(hfRoot), LARGE, 'snapshots')]: ['abc'],
    [join(hub(hfRoot), TURBO, 'snapshots')]: ['def'],
  };
  const exec: ExecFn = async (file, args) => {
    calls.push([file, ...args].join(' '));
    if (file === 'nvidia-smi') {
      if (o.nvidia) return { stdout: 'GPU 0: NVIDIA GeForce RTX 3070\n' };
      throw Object.assign(new Error('spawn nvidia-smi ENOENT'), { code: 'ENOENT' });
    }
    if (file === PY && args[0] === '-c') return { stdout: JSON.stringify(o.missingImports ?? (o.nvidia ? [] : ['nvidia.cublas'])) + '\r\n' };
    throw new Error(`unexpected exec ${file}`);
  };
  return {
    calls,
    findPython: async () => (o.python === false ? { ok: false, reason: 'not_found' } : { ok: true, path: PY, version: '3.12.8' }),
    exec,
    exists: (p) => p in files || p in dirs,
    fileSize: (p) => files[p] ?? null,
    listDir: (p) => dirs[p] ?? [],
    which: (name) => (o.onPath ?? { ffmpeg: 'C:\\ffmpeg\\bin\\ffmpeg.exe' })[name] ?? null,
    home: HOME,
    localAppData: LAD,
    ...(o.hfHome ? { hfHome: o.hfHome } : {}),
  };
}

const byId = (items: SetupItem[]) => Object.fromEntries(items.map((i) => [i.id, i]));

test('checkSetup: everything present → 8 items in order, all ok, gpu not_needed without NVIDIA', async () => {
  const items = await checkSetup(fake());
  assert.deepEqual(
    items.map((i) => i.id),
    ['python', 'ffmpeg', 'packages', 'gpu', 'whisper', 'voice', 'chat', 'tunnel'],
  );
  assert.deepEqual(
    items.map((i) => i.label),
    [
      'Python 3.12',
      'ffmpeg',
      'Python packages (faster-whisper, yt-dlp, discord.py)',
      'GPU package (NVIDIA)',
      'Whisper models (~4.6 GB)',
      'Voice model',
      'TwitchDownloaderCLI (chat signal)',
      'cloudflared (Instagram Trial Reels)',
    ],
  );
  const s = byId(items);
  for (const id of ['python', 'ffmpeg', 'packages', 'whisper', 'voice', 'chat', 'tunnel']) assert.equal(s[id]!.state, 'ok', id);
  assert.equal(s.gpu!.state, 'not_needed');
  assert.equal(s.gpu!.installable, false);
});

test('checkSetup: manualUrl only on python and ffmpeg, even when installable', async () => {
  const s = byId(await checkSetup(fake()));
  assert.equal(s.python!.manualUrl, PYTHON_DOWNLOAD_URL);
  assert.equal(s.ffmpeg!.manualUrl, 'https://www.gyan.dev/ffmpeg/builds/');
  for (const id of ['packages', 'gpu', 'whisper', 'voice', 'chat', 'tunnel']) assert.equal(s[id]!.manualUrl, undefined, id);
});

test('checkSetup: with NVIDIA and the cuBLAS package → gpu ok; without the package → missing, installable', async () => {
  assert.equal(byId(await checkSetup(fake({ nvidia: true }))).gpu!.state, 'ok');
  const gpu = byId(await checkSetup(fake({ nvidia: true, missingImports: ['nvidia.cublas'] }))).gpu!;
  assert.equal(gpu.state, 'missing');
  assert.equal(gpu.installable, true);
});

test('checkSetup: no Python → python missing; packages, gpu, whisper need Python first and are not installable', async () => {
  const deps = fake({ python: false, nvidia: true });
  const s = byId(await checkSetup(deps));
  assert.equal(s.python!.state, 'missing');
  assert.equal(s.python!.installable, true);
  for (const id of ['packages', 'gpu', 'whisper']) {
    assert.equal(s[id]!.state, 'missing', id);
    assert.equal(s[id]!.detail, 'needs Python 3.12 first', id);
    assert.equal(s[id]!.installable, false, id);
  }
  assert.ok(!deps.calls.some((c) => c.startsWith(PY)), 'no Python probe without Python');
});

test('checkSetup: packages probe printing ["discord"] → packages missing, detail names discord.py', async () => {
  const p = byId(await checkSetup(fake({ missingImports: ['discord', 'nvidia.cublas'] }))).packages!;
  assert.equal(p.state, 'missing');
  assert.match(p.detail, /discord\.py/);
  assert.doesNotMatch(p.detail, /yt-dlp/);
  assert.equal(p.installable, true);
});

test('checkSetup: the packages probe runs python -c with find_spec for the four import names', async () => {
  const deps = fake();
  await checkSetup(deps);
  const probe = deps.calls.find((c) => c.startsWith(`${PY} -c`));
  assert.ok(probe);
  for (const name of ['faster_whisper', 'yt_dlp', 'discord', 'nvidia.cublas', 'find_spec']) assert.ok(probe.includes(name), name);
});

test('checkSetup: voice file one byte short → missing, wrong size, download again', async () => {
  const deps = fake();
  const files = { [VOICE]: 26_530_308 };
  const v = byId(await checkSetup({ ...deps, fileSize: (p) => files[p] ?? deps.fileSize(p) })).voice!;
  assert.equal(v.state, 'missing');
  assert.equal(v.detail, 'wrong size, download again');
  assert.equal(v.installable, true);
});

test('checkSetup: whisper with only the turbo folder → missing', async () => {
  const root = join(HOME, '.cache', 'huggingface');
  const turboBin = join(hub(root), TURBO, 'snapshots', 'def', 'model.bin');
  const w = byId(
    await checkSetup(fake({ files: { [turboBin]: 1, [VOICE]: VOICE_MODEL_SIZE }, dirs: { [join(hub(root), TURBO, 'snapshots')]: ['def'] } })),
  ).whisper!;
  assert.equal(w.state, 'missing');
  assert.match(w.detail, /large-v3\b/);
  assert.equal(w.installable, true);
});

test('checkSetup: chat found by which but not in tools → ok', async () => {
  const files = { [VOICE]: VOICE_MODEL_SIZE };
  const c = byId(await checkSetup(fake({ files, onPath: { TwitchDownloaderCLI: 'D:\\bin\\TwitchDownloaderCLI.exe' } }))).chat!;
  assert.equal(c.state, 'ok');
  assert.equal(byId(await checkSetup(fake({ files }))).tunnel!.state, 'missing');
});

test('checkSetup: ffmpeg in the WinGet Links folder counts when it is not on PATH', async () => {
  const deps = fake({ onPath: {} });
  assert.equal(byId(await checkSetup(deps)).ffmpeg!.state, 'missing');
  const links = join(LAD, 'Microsoft', 'WinGet', 'Links', 'ffmpeg.exe');
  assert.equal(byId(await checkSetup({ ...deps, exists: (p) => p === links || deps.exists(p) })).ffmpeg!.state, 'ok');
});

test('checkSetup: hfHome set → whisper looks there, not under home', async () => {
  const hf = join('D:', 'hf');
  assert.equal(byId(await checkSetup(fake({ hfHome: hf }))).whisper!.state, 'ok');
  // Models only under home while hfHome points elsewhere: not found.
  const deps = fake();
  assert.equal(byId(await checkSetup({ ...deps, hfHome: hf })).whisper!.state, 'missing');
});

test('whichOnPath: finds name.exe in a PATH folder, null when absent', () => {
  const have = new Set([join('C:\\a', 'ffmpeg.exe')]);
  assert.equal(whichOnPath('ffmpeg', 'C:\\x;C:\\a;', (p) => have.has(p)), join('C:\\a', 'ffmpeg.exe'));
  assert.equal(whichOnPath('cloudflared', 'C:\\x;C:\\a', (p) => have.has(p)), null);
  assert.equal(whichOnPath('ffmpeg', undefined, () => true), null);
});

test('checkSetup: faster_whisper missing → whisper needs the Python packages first, not installable', async () => {
  const s = byId(await checkSetup(fake({ missingImports: ['faster_whisper', 'nvidia.cublas'] })));
  assert.equal(s.packages!.state, 'missing');
  const w = s.whisper!;
  assert.equal(w.state, 'missing');
  assert.equal(w.detail, 'needs the Python packages first');
  assert.equal(w.installable, false);
  assert.equal(w.manualUrl, undefined);
});
