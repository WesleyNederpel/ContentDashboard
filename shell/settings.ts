import { readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

export interface AppSettings {
  /** Path of the ClipEditor data folder (the OneDrive `ClipEditor` folder). Unset: the clip engine stays off. */
  clipData?: string;
}

/** `<userData>\settings.json`; tools/ce.cmd reads the same file. */
export const settingsFile = (userData: string): string => join(userData, 'settings.json');

/** The settings, tolerant: a missing, unreadable or malformed file, or a wrongly typed value, counts as not set. */
export function readSettings(file: string): AppSettings {
  try {
    const raw: unknown = JSON.parse(readFileSync(file, 'utf8'));
    if (typeof raw !== 'object' || raw === null) return {};
    const { clipData } = raw as { clipData?: unknown };
    return typeof clipData === 'string' && clipData.trim() ? { clipData: clipData.trim() } : {};
  } catch {
    return {};
  }
}

/** The file operations writeSettings uses; a test swaps `rename` to simulate a crash. */
export type WriteOps = { write: (file: string, text: string) => void; rename: (from: string, to: string) => void };

const REAL_OPS: WriteOps = { write: (f, t) => writeFileSync(f, t, 'utf8'), rename: renameSync };

/** Saves the settings atomically (temp file, then rename), keeping keys this app does not know. A failed write leaves the old file. */
export function writeSettings(file: string, s: AppSettings, ops: Partial<WriteOps> = {}): void {
  const { write, rename } = { ...REAL_OPS, ...ops };
  let existing: Record<string, unknown> = {};
  try {
    const raw: unknown = JSON.parse(readFileSync(file, 'utf8'));
    if (typeof raw === 'object' && raw !== null && !Array.isArray(raw)) existing = raw as Record<string, unknown>;
  } catch {
    // missing or malformed: start fresh
  }
  const next = { ...existing };
  if (s.clipData?.trim()) next['clipData'] = s.clipData.trim();
  else delete next['clipData'];
  const tmp = `${file}.${process.pid}.tmp`;
  try {
    write(tmp, JSON.stringify(next, null, 2) + '\n');
    rename(tmp, file);
  } catch (err) {
    rmSync(tmp, { force: true });
    throw err;
  }
}
