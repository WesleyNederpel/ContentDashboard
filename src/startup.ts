import type { Server } from 'node:http';

export interface StartupSteps {
  listen(): Promise<void>;
  initAuth(): Promise<void>;
  startEventSub(): void;
  /** Returns a function that stops the validation timer. */
  startValidation(): () => void;
}

/**
 * The overlay must be reachable as soon as possible (OBS may load it at logon and never reload),
 * so the server listens first. A failing listen rejects before secrets.bin is touched.
 */
export async function startup(steps: StartupSteps): Promise<() => void> {
  await steps.listen();
  await steps.initAuth();
  steps.startEventSub();
  return steps.startValidation();
}

/** server.listen as a promise that rejects on a listen error such as EADDRINUSE. */
export function listen(server: Server, port: number, host: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const onError = (e: Error) => {
      server.off('listening', onListening);
      reject(e);
    };
    const onListening = () => {
      server.off('error', onError);
      resolve();
    };
    server.once('error', onError);
    server.once('listening', onListening);
    server.listen(port, host);
  });
}
