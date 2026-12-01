import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { checkClipFolder } from '../../shell/clip-folder.ts';

const root = join('D:', 'Vault', 'ClipEditor');
const present = (...paths: string[]) => (p: string) => paths.includes(p);

test('a folder with CLAUDE.md and notes/ is accepted', () => {
  assert.deepEqual(checkClipFolder(root, present(root, join(root, 'CLAUDE.md'), join(root, 'notes'))), { ok: true });
});

test('a folder that does not exist is missing', () => {
  assert.deepEqual(checkClipFolder(root, present()), { ok: false, reason: 'missing' });
  assert.deepEqual(checkClipFolder('  ', present()), { ok: false, reason: 'missing' });
});

test('a folder without CLAUDE.md or without notes/ is not a ClipEditor folder', () => {
  assert.deepEqual(checkClipFolder(root, present(root)), { ok: false, reason: 'no_clipeditor' });
  assert.deepEqual(checkClipFolder(root, present(root, join(root, 'CLAUDE.md'))), { ok: false, reason: 'no_clipeditor' });
  assert.deepEqual(checkClipFolder(root, present(root, join(root, 'notes'))), { ok: false, reason: 'no_clipeditor' });
});
