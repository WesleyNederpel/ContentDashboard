import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, rmSync, readFileSync, existsSync, readdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { readSettings, settingsFile, writeSettings } from '../../shell/settings.ts';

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

test('writeSettings then readSettings round-trips and keeps unknown keys', () => {
  withFile(JSON.stringify({ clipData: 'D:\\Old', other: { a: 1 } }), (f) => {
    writeSettings(f, { clipData: 'D:\\New' });
    assert.deepEqual(readSettings(f), { clipData: 'D:\\New' });
    assert.deepEqual(JSON.parse(readFileSync(f, 'utf8')), { clipData: 'D:\\New', other: { a: 1 } });
  });
});

test('writeSettings creates the file and leaves no temp file behind', () => {
  withFile(null, (f) => {
    writeSettings(f, { clipData: 'E:\\Clip' });
    assert.deepEqual(readSettings(f), { clipData: 'E:\\Clip' });
    assert.equal(existsSync(f), true);
    assert.deepEqual(readdirSync(dirname(f)), ['settings.json']);
  });
});

test('writeSettings over a malformed file starts fresh', () => {
  withFile('{not json', (f) => {
    writeSettings(f, { clipData: 'E:\\Clip' });
    assert.deepEqual(readSettings(f), { clipData: 'E:\\Clip' });
  });
});

test('a crash between the write and the rename leaves the old file', () => {
  withFile(JSON.stringify({ clipData: 'D:\\Old' }), (f) => {
    assert.throws(() => writeSettings(f, { clipData: 'D:\\New' }, { rename: () => { throw new Error('crash'); } }), /crash/);
    assert.deepEqual(readSettings(f), { clipData: 'D:\\Old' });
    assert.deepEqual(readdirSync(dirname(f)), ['settings.json']);
  });
});

test('streams is read only when the file holds a boolean', () => {
  withFile(JSON.stringify({ streams: false }), (f) => assert.deepEqual(readSettings(f), { streams: false }));
  withFile(JSON.stringify({ streams: 'no' }), (f) => assert.deepEqual(readSettings(f), {}));
});

test('writing streams and clipData keeps both, in either order', () => {
  withFile(null, (f) => {
    writeSettings(f, { streams: false });
    writeSettings(f, { clipData: 'D:\\C' });
    assert.deepEqual(readSettings(f), { clipData: 'D:\\C', streams: false });
    writeSettings(f, { streams: true });
    assert.deepEqual(readSettings(f), { clipData: 'D:\\C', streams: true });
  });
});
