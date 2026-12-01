import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? files(p) : [p];
  });
}

const sources = files('ui').filter((p) => /\.(ts|html|css|js)$/.test(p));

test('ui/ has files to check', () => {
  assert.ok(sources.length > 10);
});

test('no link to the old Live page (paneel) anywhere in ui/', () => {
  const hits = sources.filter((p) => /paneel/i.test(readFileSync(p, 'utf8')));
  assert.deepEqual(hits, []);
});

test('no link to the old clip dashboard page (localhost:8765 root) in ui/', () => {
  // a page link ends the origin with a slash and a closing quote; media / API URLs have a path after it
  const page = /localhost:8765\/?["'`]/;
  const hits = sources.filter((p) => readFileSync(p, 'utf8').split('\n').some((l) => page.test(l) && !/CLIP_BASE\s*=/.test(l) && !/Content-Security-Policy/.test(l)));
  assert.deepEqual(hits, []);
});
