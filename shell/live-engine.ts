import { fork as nodeFork, type ChildProcess } from 'node:child_process';
import { join } from 'node:path';
import type { EngineSpec } from './engines.ts';

export const LIVE_PORT = 4790;

export interface AppPaths {
  isPackaged: boolean;
  /** Electron's app.getAppPath(): the repo root in dev, `...\resources\app.asar` when packaged. */
  appPath: string;
  /** The app's own executable; run with ELECTRON_RUN_AS_NODE it is a plain Node. */
  execPath: string;
}

type Fork = typeof nodeFork;

/**
 * Where the engine bundle and its web files live. A child Node process cannot read inside app.asar,
 * so a packaged app uses the `app.asar.unpacked` twin (electron-builder `asarUnpack: out/engines/**`).
 */
export function liveEnginePaths(app: AppPaths): { script: string; webRoot: string } {
  const base = app.isPackaged ? `${app.appPath}.unpacked` : app.appPath;
  const dir = join(base, 'out', 'engines', 'live');
  return { script: join(dir, 'main.mjs'), webRoot: join(dir, 'web') };
}

export function liveEngineSpec(app: AppPaths, fork: Fork = nodeFork): EngineSpec {
  const { script, webRoot } = liveEnginePaths(app);
  return {
    name: 'live',
    port: LIVE_PORT,
    statusUrl: `http://127.0.0.1:${LIVE_PORT}/api/status`,
    spawn(): ChildProcess {
      return fork(script, [], {
        execPath: app.execPath,
        execArgv: [], // no dev --inspect in the child
        env: { ...process.env, ELECTRON_RUN_AS_NODE: '1', STREAM_CREDITS_WEB_ROOT: webRoot },
        stdio: ['ignore', 'ignore', 'ignore', 'ipc'],
        windowsHide: true,
      });
    },
  };
}
