import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { readSettings, settingsFile } from '../../shell/settings.ts';

function withFile(content: string | null, fn: (file: string) => void): void {
  const dir = mkdtempSync(join(tmpdir(), 'settings-'));
  try {
    const file = settingsFile(dir);
    if (content !== null) writeFileSync(file, content);
    fn(file);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test('clipData is read from <userData>/settings.json', () => {
  withFile(JSON.stringify({ clipData: ' D:\\ClipEditor ' }), (f) => assert.deepEqual(readSettings(f), { clipData: 'D:\\ClipEditor' }));
});

test('missing, malformed or wrongly typed settings count as not set', () => {
  withFile(null, (f) => assert.deepEqual(readSettings(f), {}));
  withFile('{not json', (f) => assert.deepEqual(readSettings(f), {}));
  withFile('[]', (f) => assert.deepEqual(readSettings(f), {}));
  withFile(JSON.stringify({ clipData: 5 }), (f) => assert.deepEqual(readSettings(f), {}));
  withFile(JSON.stringify({ clipData: '  ' }), (f) => assert.deepEqual(readSettings(f), {}));
});
