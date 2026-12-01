// What the Library screen shows, as plain data. Old code: engines/clip/dashboard/app.js (library tab).
import { clipMediaUrl } from '../api.ts';
import { arr, str } from './activity-model.ts';

export const LIBRARY_LIMIT = 300;
const AUDIO = ['.mp3', '.wav', '.ogg', '.m4a', '.flac', '.aac', '.opus'];
const IMAGE = ['.png', '.jpg', '.jpeg', '.webp', '.gif'];

export type MediaKind = 'audio' | 'image' | 'video';
export type LibraryRow = { kind: string; path: string; name: string; ext: string; sizeLabel: string; url: string; media: MediaKind; tags: string[] };

export function mediaKind(ext: string): MediaKind {
  const e = ext.toLowerCase();
  return AUDIO.includes(e) ? 'audio' : IMAGE.includes(e) ? 'image' : 'video';
}

/** The files of `GET /api/library` that match `filter` (name, path, tags, description; case-insensitive). */
export function libraryRows(data: unknown, filter: string): LibraryRow[] {
  const q = filter.trim().toLowerCase();
  const rows: LibraryRow[] = [];
  for (const i of arr(data)) {
    const path = str(i.path);
    const kind = str(i.kind);
    if (!path || !kind) continue;
    const tags = Array.isArray(i.tags) ? i.tags.map(str) : [];
    const name = str(i.name) || path;
    const hay = [name, path, str(i.description), ...tags].join('\n').toLowerCase();
    if (q && !hay.includes(q)) continue;
    const base = path.slice(path.lastIndexOf('/') + 1);
    const dot = base.lastIndexOf('.');
    const ext = str(i.ext) || (dot >= 0 ? base.slice(dot) : '');
    const size = Number(i.size);
    rows.push({
      kind, path, name, ext, tags,
      sizeLabel: `${Number.isFinite(size) ? (size / 1024).toFixed(0) : '?'} KB`,
      url: clipMediaUrl('media', kind, ...path.split('/')),
      media: mediaKind(ext),
    });
  }
  return rows;
}
