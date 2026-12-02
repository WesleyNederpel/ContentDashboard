import type { EngineStatusLike } from './engine-labels.ts';
import type { SetupId, SetupItem } from '../shell/setup-check.ts';
import type { PickResult } from './screens/settings-model.ts';

export interface StreamAppApi {
  version(): Promise<string>;
  updateStatus(): Promise<{ state: string; error: string; notes: string }>;
  checkForUpdates(): Promise<void>;
  restartToUpdate(): Promise<{ installed: boolean; reason: string }>;
  onUpdateState(cb: (s: { state: string; error?: string; notes?: string }) => void): void;
  settingsGet(): Promise<{ clipData?: string; streams: boolean }>;
  setStreams(on: boolean): Promise<{ applied: boolean; reason?: string }>;
  setupCheck(): Promise<SetupItem[]>;
  setupInstall(id: SetupId): Promise<{ ok: true; restartClip: boolean } | { ok: false; error: string; manualUrl?: string }>;
  onSetupLine(cb: (msg: { id: SetupId; line: string }) => void): void;
  pickClipFolder(): Promise<PickResult>;
  enginesStatus(): Promise<EngineStatusLike[]>;
  onEnginesStatus(cb: (engines: EngineStatusLike[]) => void): void;
}

/** The preload bridge; undefined when the page runs outside Electron. */
export const streamApp = (window as unknown as { streamApp?: StreamAppApi }).streamApp;
