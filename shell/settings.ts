import { readFileSync } from 'node:fs';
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
