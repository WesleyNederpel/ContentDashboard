import { join } from 'node:path';

export type ClipFolderCheck = { ok: true } | { ok: false; reason: 'missing' | 'no_clipeditor' };

/** A ClipEditor folder holds `CLAUDE.md` and a `notes/` folder (the project's own marker files). */
export function checkClipFolder(path: string, exists: (p: string) => boolean): ClipFolderCheck {
  const dir = path.trim();
  if (!dir || !exists(dir)) return { ok: false, reason: 'missing' };
  if (!exists(join(dir, 'CLAUDE.md')) || !exists(join(dir, 'notes'))) return { ok: false, reason: 'no_clipeditor' };
  return { ok: true };
}
