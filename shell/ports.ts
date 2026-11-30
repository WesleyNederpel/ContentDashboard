import { connect as netConnect } from 'node:net';
import { realpathSync } from 'node:fs';
import { resolve as resolvePath } from 'node:path';

export type PortOwner = 'free' | 'ours' | 'other';

export interface PortDeps {
  /** True when something accepts a TCP connection on the port. Never binds the port. */
  connect(port: number): Promise<boolean>;
  /** True when the url answers with an OK response. */
  fetchOk(url: string): Promise<boolean>;
  /** The url's JSON body when it answers 200 with JSON, else null. Only engineOwner needs it. */
  fetchJson?(url: string): Promise<unknown>;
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
  fetchJson: async (url) => {
    try {
      const r = await fetch(url, { signal: AbortSignal.timeout(TIMEOUT_MS) });
      return r.ok ? await r.json() : null;
    } catch {
      return null;
    }
  },
};

/** Who is on the port: nobody (free), our engine (it answers statusUrl) or another program. Starts nothing. */
export async function portOwner(port: number, statusUrl: string, deps: PortDeps = realDeps): Promise<PortOwner> {
  if (!(await deps.connect(port))) return 'free';
  return (await deps.fetchOk(statusUrl)) ? 'ours' : 'other';
}

// Python reports Path.resolve() (long names, junctions followed): compare real paths, plain resolve when the path does not exist.
const realPath = (p: string): string => {
  try {
    return realpathSync.native(p);
  } catch {
    return resolvePath(p);
  }
};
const samePath = (a: string, b: string): boolean => realPath(a).toLowerCase() === realPath(b).toLowerCase();

/**
 * Like portOwner, but 'ours' needs the engine's identity: the url (the clip engine's /api/engine) must answer
 * `{"engine": true, "code": <dir>}` with `code` equal to this app's clip code dir (case-insensitive, normalized). An
 * older dashboard on the same port gives 404 here, and an engine running another copy of the code (an old install,
 * a dev checkout) is someone else's, so both are 'other'.
 */
export async function engineOwner(port: number, identityUrl: string, expectedCode: string, deps: PortDeps = realDeps): Promise<PortOwner> {
  if (!(await deps.connect(port))) return 'free';
  const body = await (deps.fetchJson ?? (async () => null))(identityUrl);
  if (typeof body !== 'object' || body === null) return 'other';
  const { engine, code } = body as { engine?: unknown; code?: unknown };
  return engine === true && typeof code === 'string' && code !== '' && samePath(code, expectedCode) ? 'ours' : 'other';
}
