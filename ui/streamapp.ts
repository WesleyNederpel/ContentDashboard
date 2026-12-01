import type { EngineStatusLike } from './engine-labels.ts';
import type { PickResult } from './screens/settings-model.ts';

export interface StreamAppApi {
  version(): Promise<string>;
  updateStatus(): Promise<{ state: string; error: string; notes: string }>;
  checkForUpdates(): Promise<void>;
  restartToUpdate(): Promise<{ installed: boolean; reason: string }>;
  onUpdateState(cb: (s: { state: string; error?: string; notes?: string }) => void): void;
  settingsGet(): Promise<{ clipData?: string }>;
  pickClipFolder(): Promise<PickResult>;
  enginesStatus(): Promise<EngineStatusLike[]>;
  onEnginesStatus(cb: (engines: EngineStatusLike[]) => void): void;
}

/** The preload bridge; undefined when the page runs outside Electron. */
export const streamApp = (window as unknown as { streamApp?: StreamAppApi }).streamApp;
