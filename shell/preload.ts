import { contextBridge, ipcRenderer } from 'electron';

export type EngineStatus = {
  name: 'live' | 'clip';
  state: 'off' | 'starting' | 'running' | 'crashed' | 'port_in_use' | 'missing_runtime';
  reason?: string;
};

contextBridge.exposeInMainWorld('streamApp', {
  version: (): Promise<string> => ipcRenderer.invoke('app:version'),
  updateStatus: (): Promise<{ state: string; error: string; notes: string }> => ipcRenderer.invoke('update:status'),
  checkForUpdates: (): Promise<void> => ipcRenderer.invoke('update:check'),
  restartToUpdate: (): Promise<{ installed: boolean; reason: string }> => ipcRenderer.invoke('update:restart'),
  settingsGet: (): Promise<{ clipData?: string; streams: boolean }> => ipcRenderer.invoke('settings:get'),
  setStreams: (on: boolean): Promise<{ applied: boolean; reason?: string }> => ipcRenderer.invoke('settings:setStreams', on),
  pickClipFolder: (): Promise<unknown> => ipcRenderer.invoke('settings:pickClipFolder'),
  engineRequest: (req: unknown): Promise<unknown> => ipcRenderer.invoke('engine:request', req),
  enginesStatus: (): Promise<EngineStatus[]> => ipcRenderer.invoke('engines:get'),
  onEnginesStatus: (cb: (engines: EngineStatus[]) => void): void => {
    ipcRenderer.on('engines:status', (_e, engines: EngineStatus[]) => cb(engines));
  },
  onUpdateState: (cb: (s: { state: string; error?: string; notes?: string }) => void): void => {
    ipcRenderer.on('update:state', (_e, s: { state: string; error?: string; notes?: string }) => cb(s));
  },
});
