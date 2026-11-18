import { spawn } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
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

export class SecretStore {
  private readonly path: string;
  private readonly protector: Protector;

  constructor(path: string, protector: Protector) {
    this.path = path;
    this.protector = protector;
  }

  async load(): Promise<TwitchSecrets | null> {
    let raw: Buffer;
    try {
      raw = await readFile(this.path);
    } catch (e) {
      if ((e as NodeJS.ErrnoException).code === 'ENOENT') return null;
      throw e;
    }
    return JSON.parse(await this.protector.unprotect(raw)) as TwitchSecrets;
  }

  async save(s: TwitchSecrets): Promise<void> {
    const enc = await this.protector.protect(JSON.stringify(s));
    await mkdir(dirname(this.path), { recursive: true });
    await writeFile(this.path, enc);
  }
}
