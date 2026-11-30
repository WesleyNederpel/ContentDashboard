import { connect as netConnect } from 'node:net';

export type PortOwner = 'free' | 'ours' | 'other';

export interface PortDeps {
  /** True when something accepts a TCP connection on the port. Never binds the port. */
  connect(port: number): Promise<boolean>;
  /** True when the url answers with an OK response. */
  fetchOk(url: string): Promise<boolean>;
}

const TIMEOUT_MS = 1_000;

const realDeps: PortDeps = {
  connect: (port) =>
    new Promise((resolve) => {
      const s = netConnect({ port, host: '127.0.0.1' });
      const end = (ok: boolean): void => {
        s.destroy();
        resolve(ok);
      };
      s.setTimeout(TIMEOUT_MS, () => end(true)); // silent listener: still occupied
      s.once('connect', () => end(true));
      s.once('error', () => end(false));
    }),
  fetchOk: async (url) => {
    try {
      const r = await fetch(url, { signal: AbortSignal.timeout(TIMEOUT_MS) });
      return r.ok;
    } catch {
      return false;
    }
  },
};

/** Who is on the port: nobody (free), our engine (it answers statusUrl) or another program. Starts nothing. */
export async function portOwner(port: number, statusUrl: string, deps: PortDeps = realDeps): Promise<PortOwner> {
  if (!(await deps.connect(port))) return 'free';
  return (await deps.fetchOk(statusUrl)) ? 'ours' : 'other';
}
