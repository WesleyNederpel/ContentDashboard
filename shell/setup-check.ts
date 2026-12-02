import { join } from 'node:path';
import { PYTHON_DOWNLOAD_URL, type ExecFn, type PythonResult } from './python.ts';

export type SetupId = 'python' | 'ffmpeg' | 'packages' | 'gpu' | 'whisper' | 'voice' | 'chat' | 'tunnel';
export type SetupItem = { id: SetupId; label: string; state: 'ok' | 'missing' | 'not_needed'; detail: string; installable: boolean; manualUrl?: string };

export const SETUP_IDS: readonly SetupId[] = ['python', 'ffmpeg', 'packages', 'gpu', 'whisper', 'voice', 'chat', 'tunnel'];
export const isSetupId = (v: unknown): v is SetupId => typeof v === 'string' && (SETUP_IDS as readonly string[]).includes(v);

export const FFMPEG_DOWNLOAD_URL = 'https://www.gyan.dev/ffmpeg/builds/';
export const VOICE_MODEL_SIZE = 26_530_309;
const NEEDS_PYTHON = 'needs Python 3.12 first';

const LABELS: Record<SetupId, string> = {
  python: 'Python 3.12',
  ffmpeg: 'ffmpeg',
  packages: 'Python packages (faster-whisper, yt-dlp, discord.py)',
  gpu: 'GPU package (NVIDIA)',
  whisper: 'Whisper models (~4.6 GB)',
  voice: 'Voice model',
  chat: 'TwitchDownloaderCLI (chat signal)',
  tunnel: 'cloudflared (Instagram Trial Reels)',
};

/** Import name → pip name, for the packages probe. */
const PACKAGES: Record<string, string> = { faster_whisper: 'faster-whisper', yt_dlp: 'yt-dlp', discord: 'discord.py' };
const CUBLAS = 'nvidia.cublas';

// Prints a JSON list of the import names find_spec cannot find (a missing parent package raises: counts as missing).
const PROBE_CODE = [
  'import importlib.util as u, json',
  'def gone(n):',
  '    try: return u.find_spec(n) is None',
  '    except Exception: return True',
  `print(json.dumps([n for n in ${JSON.stringify([...Object.keys(PACKAGES), CUBLAS])} if gone(n)]))`,
].join('\n');

const WHISPER_MODELS: Array<[name: string, folder: string]> = [
  ['large-v3', 'models--Systran--faster-whisper-large-v3'],
  ['large-v3-turbo', 'models--mobiuslabsgmbh--faster-whisper-large-v3-turbo'],
];

export interface SetupDeps {
  findPython(): Promise<PythonResult>;
  exec: ExecFn;
  exists(p: string): boolean;
  fileSize(p: string): number | null;
  /** The entries of a folder; [] when it is missing or unreadable (for `snapshots\*`). */
  listDir(p: string): string[];
  which(name: string): string | null;
  home: string;
  localAppData: string;
  hfHome?: string;
}

/** The clip engine's tools and models folders (never new locations). */
export const toolsDir = (home: string): string => join(home, '.cache', 'clipeditor', 'tools');
export const voiceModelPath = (home: string): string => join(home, '.cache', 'clipeditor', 'models', 'voxceleb_resnet34_LM.onnx');

/** `name.exe` in one of the PATH folders, or null. */
export function whichOnPath(name: string, pathVar: string | undefined, exists: (p: string) => boolean): string | null {
  for (const dir of (pathVar ?? '').split(';')) {
    if (!dir.trim()) continue;
    const candidate = join(dir.trim(), `${name}.exe`);
    if (exists(candidate)) return candidate;
  }
  return null;
}

/** An NVIDIA card is there when `nvidia-smi -L` runs. */
export async function hasNvidia(exec: ExecFn): Promise<boolean> {
  try {
    await exec('nvidia-smi', ['-L']);
    return true;
  } catch {
    return false;
  }
}

/** The import names the Python probe could not find; null when the probe itself failed. */
async function missingImports(exec: ExecFn, python: string): Promise<string[] | null> {
  try {
    const { stdout } = await exec(python, ['-c', PROBE_CODE]);
    const last = stdout.split(/\r?\n/).map((l) => l.trim()).filter(Boolean).at(-1) ?? '';
    const list: unknown = JSON.parse(last);
    return Array.isArray(list) && list.every((x) => typeof x === 'string') ? list : null;
  } catch {
    return null;
  }
}

const item = (id: SetupId, state: SetupItem['state'], detail: string, installable: boolean): SetupItem => ({
  id,
  label: LABELS[id],
  state,
  detail,
  installable,
  ...(id === 'python' ? { manualUrl: PYTHON_DOWNLOAD_URL } : id === 'ffmpeg' ? { manualUrl: FFMPEG_DOWNLOAD_URL } : {}),
});

function toolItem(id: 'chat' | 'tunnel', exe: string, deps: SetupDeps): SetupItem {
  const inTools = join(toolsDir(deps.home), `${exe}.exe`);
  if (deps.exists(inTools)) return item(id, 'ok', inTools, true);
  const onPath = deps.which(exe);
  return onPath ? item(id, 'ok', onPath, true) : item(id, 'missing', 'not installed', true);
}

/** What this PC has of what the clip engine needs, in the order of the setup list. Every probe is injected. */
export async function checkSetup(deps: SetupDeps): Promise<SetupItem[]> {
  const py = await deps.findPython();
  const python = py.ok ? py.path : null;
  const [nvidia, missing] = await Promise.all([hasNvidia(deps.exec), python ? missingImports(deps.exec, python) : Promise.resolve(null)]);
  const items: SetupItem[] = [];

  items.push(
    py.ok
      ? item('python', 'ok', `Python ${py.version}`, true)
      : item('python', 'missing', py.reason === 'wrong_version' ? 'another Python version found, 3.12 is needed' : 'not found', true),
  );

  const links = join(deps.localAppData, 'Microsoft', 'WinGet', 'Links', 'ffmpeg.exe');
  const ffmpeg = deps.which('ffmpeg') ?? (deps.exists(links) ? links : null);
  items.push(ffmpeg ? item('ffmpeg', 'ok', ffmpeg, true) : item('ffmpeg', 'missing', 'not found', true));

  if (!python) items.push(item('packages', 'missing', NEEDS_PYTHON, false));
  else if (!missing) items.push(item('packages', 'missing', 'could not check the packages', true));
  else {
    const absent = Object.keys(PACKAGES).filter((n) => missing.includes(n)).map((n) => PACKAGES[n]);
    items.push(absent.length ? item('packages', 'missing', `missing: ${absent.join(', ')}`, true) : item('packages', 'ok', 'installed', true));
  }

  if (!nvidia) items.push(item('gpu', 'not_needed', 'no NVIDIA card', false));
  else if (!python) items.push(item('gpu', 'missing', NEEDS_PYTHON, false));
  else if (!missing || missing.includes(CUBLAS)) items.push(item('gpu', 'missing', 'nvidia-cublas-cu12 not installed', true));
  else items.push(item('gpu', 'ok', 'installed', true));

  if (!python) items.push(item('whisper', 'missing', NEEDS_PYTHON, false));
  else if (missing?.includes('faster_whisper')) items.push(item('whisper', 'missing', 'needs the Python packages first', false));
  else {
    const hub = join(deps.hfHome ?? join(deps.home, '.cache', 'huggingface'), 'hub');
    const absent = WHISPER_MODELS.filter(([, folder]) => {
      const snapshots = join(hub, folder, 'snapshots');
      return !deps.listDir(snapshots).some((s) => deps.exists(join(snapshots, s, 'model.bin')));
    }).map(([name]) => name);
    items.push(absent.length ? item('whisper', 'missing', `missing: ${absent.join(', ')}`, true) : item('whisper', 'ok', 'large-v3 and large-v3-turbo', true));
  }

  const size = deps.fileSize(voiceModelPath(deps.home));
  items.push(
    size === VOICE_MODEL_SIZE
      ? item('voice', 'ok', 'installed', true)
      : item('voice', 'missing', size === null ? 'not downloaded' : 'wrong size, download again', true),
  );

  items.push(toolItem('chat', 'TwitchDownloaderCLI', deps));
  items.push(toolItem('tunnel', 'cloudflared', deps));
  return items;
}
