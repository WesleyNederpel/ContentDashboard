import { contextBridge, ipcRenderer } from 'electron';

contextBridge.exposeInMainWorld('streamApp', {
  version: (): Promise<string> => ipcRenderer.invoke('app:version'),
  updateStatus: (): Promise<{ state: string; error: string }> => ipcRenderer.invoke('update:status'),
  checkForUpdates: (): Promise<void> => ipcRenderer.invoke('update:check'),
  restartToUpdate: (): Promise<{ installed: boolean; reason: string }> => ipcRenderer.invoke('update:restart'),
  onUpdateState: (cb: (state: string) => void): void => {
    ipcRenderer.on('update:state', (_e, state: string) => cb(state));
  },
});
