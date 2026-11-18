import { appendFileSync, mkdirSync, readdirSync, rmSync } from 'node:fs';
import { join } from 'node:path';

export interface Logger {
  info(msg: string, meta?: Record<string, unknown>): void;
  warn(msg: string, meta?: Record<string, unknown>): void;
  error(msg: string, meta?: Record<string, unknown>): void;
}

const RETENTION_DAYS = 14;
const FILE_RE = /^(\d{4})-(\d{2})-(\d{2})\.log$/;

function localDate(d: Date): string {
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function pruneOld(dir: string, now: Date): void {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  for (const name of readdirSync(dir)) {
    const m = FILE_RE.exec(name);
    if (!m) continue;
    const fileDay = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    const ageDays = Math.round((today.getTime() - fileDay.getTime()) / 86_400_000);
    if (ageDays > RETENTION_DAYS) {
      try {
        rmSync(join(dir, name), { force: true });
      } catch {
        // best effort: a locked old log must never stop the app
      }
    }
  }
}

export function createLogger(dir: string, now: () => Date = () => new Date()): Logger {
  mkdirSync(dir, { recursive: true });
  let prunedFor = '';

  function write(level: string, msg: string, meta?: Record<string, unknown>): void {
    const at = now();
    const day = localDate(at);
    try {
      if (day !== prunedFor) {
        prunedFor = day;
        pruneOld(dir, at);
      }
      const tail = meta && Object.keys(meta).length > 0 ? ` ${JSON.stringify(meta)}` : '';
      appendFileSync(join(dir, `${day}.log`), `${at.toISOString()} ${level} ${msg}${tail}\n`);
    } catch {
      // logging must never crash the app
    }
  }

  return {
    info: (msg, meta) => write('INFO', msg, meta),
    warn: (msg, meta) => write('WARN', msg, meta),
    error: (msg, meta) => write('ERROR', msg, meta),
  };
}
