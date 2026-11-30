import { spawn } from 'node:child_process';
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';

export interface TwitchSecrets {
  clientId: string;
  clientSecret: string;
  accessToken?: string;
  refreshToken?: string;
  userId?: string;
  login?: string;
}

export interface Protector {
  protect(plain: string): Promise<Buffer>;
  unprotect(data: Buffer): Promise<string>;
}

// Input and output travel as base64 text over stdin/stdout; nothing secret is ever an argument.
const PROTECT_SCRIPT =
  "Add-Type -AssemblyName System.Security;" +
  "$b=[Convert]::FromBase64String([Console]::In.ReadToEnd().Trim());" +
  "$o=[Security.Cryptography.ProtectedData]::Protect($b,$null,[Security.Cryptography.DataProtectionScope]::CurrentUser);" +
  "[Console]::Out.Write([Convert]::ToBase64String($o))";
const UNPROTECT_SCRIPT =
  "Add-Type -AssemblyName System.Security;" +
  "$b=[Convert]::FromBase64String([Console]::In.ReadToEnd().Trim());" +
  "$o=[Security.Cryptography.ProtectedData]::Unprotect($b,$null,[Security.Cryptography.DataProtectionScope]::CurrentUser);" +
  "[Console]::Out.Write([Convert]::ToBase64String($o))";

export function createDpapiProtector(spawnFn: typeof spawn): Protector {
  function run(script: string, input: Buffer): Promise<Buffer> {
    return new Promise((resolve, reject) => {
      const child = spawnFn('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], {
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true,
      });
      const out: Buffer[] = [];
      child.stdout?.on('data', (d: Buffer) => out.push(Buffer.from(d)));
      // stderr is drained but never surfaced: it could echo input.
      child.stderr?.on('data', () => {});
      child.on('error', () => reject(new Error('DPAPI: could not start PowerShell')));
      child.on('close', (code: number | null) => {
        if (code !== 0) {
          reject(new Error(`DPAPI: PowerShell exited with code ${code}`));
          return;
        }
        try {
          resolve(Buffer.from(Buffer.concat(out).toString('utf8').trim(), 'base64'));
        } catch {
          reject(new Error('DPAPI: unreadable PowerShell output'));
        }
      });
      child.stdin?.on('error', () => {});
      child.stdin?.end(input.toString('base64'));
    });
  }

  return {
    protect: (plain) => run(PROTECT_SCRIPT, Buffer.from(plain, 'utf8')),
    async unprotect(data) {
      return (await run(UNPROTECT_SCRIPT, data)).toString('utf8');
    },
  };
}

export const dpapiProtector: Protector = createDpapiProtector(spawn);

/** The file operations save() needs; injectable so tests can check the write order. */
export interface SecretIo {
  mkdir(path: string, opts: { recursive: true }): Promise<unknown>;
  writeFile(path: string, data: Buffer): Promise<void>;
  rename(from: string, to: string): Promise<void>;
}

const nodeIo: SecretIo = { mkdir, writeFile, rename };

export class SecretStore<T = TwitchSecrets> {
  private readonly path: string;
  private readonly protector: Protector;
  private readonly io: SecretIo;

  constructor(path: string, protector: Protector, io: SecretIo = nodeIo) {
    this.path = path;
    this.protector = protector;
    this.io = io;
  }

  async load(): Promise<T | null> {
    let raw: Buffer;
    try {
      raw = await readFile(this.path);
    } catch (e) {
      if ((e as NodeJS.ErrnoException).code === 'ENOENT') return null;
      throw e;
    }
    return JSON.parse(await this.protector.unprotect(raw)) as T;
  }

  /** Atomic: a crash halfway leaves the old file intact instead of a truncated, unreadable one. */
  async save(s: T): Promise<void> {
    const enc = await this.protector.protect(JSON.stringify(s));
    await this.io.mkdir(dirname(this.path), { recursive: true });
    const tmp = `${this.path}.tmp`;
    await this.io.writeFile(tmp, enc);
    await this.io.rename(tmp, this.path);
  }
}

/**
 * Shared by the setup scripts. An unreadable secrets file (e.g. made by another Windows user, or
 * damaged) is overwritten after a warning; tokens survive only when the client ID is unchanged.
 */
export async function saveClientSetup<T extends { clientId: string; clientSecret: string }>(
  store: SecretStore<T>,
  clientId: string,
  clientSecret: string,
  warn: (message: string) => void,
  unreadableWarning: string,
): Promise<void> {
  let existing: T | null = null;
  try {
    existing = await store.load();
  } catch {
    warn(unreadableWarning);
  }
  // A new client invalidates old tokens; keep them only when the client ID is unchanged.
  const keep = existing && existing.clientId === clientId ? existing : {};
  await store.save({ ...keep, clientId, clientSecret } as T);
}

/** Used by `npm run setup:twitch`. */
export function saveSetupSecrets(
  store: SecretStore,
  clientId: string,
  clientSecret: string,
  warn: (message: string) => void,
): Promise<void> {
  return saveClientSetup(
    store,
    clientId,
    clientSecret,
    warn,
    'Het bestaande secrets.bin kon niet worden gelezen; het wordt overschreven. Log daarna opnieuw in via /auth/twitch.',
  );
}
