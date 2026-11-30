import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse } from 'yaml';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const workflow = parse(readFileSync(join(root, '.github', 'workflows', 'release.yml'), 'utf8'));
const steps: { name?: string; run?: string }[] = workflow.jobs.release.steps;
const runs = steps.map((s) => s.run ?? '');
const indexOf = (pattern: RegExp) => runs.findIndex((r) => pattern.test(r));

// electron-builder 26 creates one publisher per artifact when they finish together, and each
// publisher creates its own release when none exists: v0.1.0 came out as two releases with the
// files split between them. A draft made before the build gives every publisher the same release.
test('the release is created as one draft before electron-builder uploads', () => {
  const create = indexOf(/gh release create[^\n]*--draft/);
  const build = indexOf(/electron-builder[^\n]*--publish always/);
  assert.ok(create >= 0, 'a step creates the draft release');
  assert.ok(build >= 0, 'electron-builder publishes');
  assert.ok(create < build, 'draft exists before the upload');
});

test('the draft is published only after all three update files are on it', () => {
  const build = indexOf(/electron-builder[^\n]*--publish always/);
  const verify = indexOf(/latest\.yml/);
  const publish = indexOf(/gh release edit[^\n]*--draft=false/);
  assert.ok(verify > build, 'a step after the upload checks the assets');
  for (const file of ['latest.yml', '.exe', '.exe.blockmap']) {
    assert.ok(runs[verify].includes(file), `the check names ${file}`);
  }
  assert.ok(publish > verify, 'the draft is published after the check');
});

test('a re-run first removes earlier releases of the same tag', () => {
  const cleanup = indexOf(/-X DELETE[^\n]*releases\//);
  const create = indexOf(/gh release create[^\n]*--draft/);
  assert.ok(cleanup >= 0, 'old releases of this tag are deleted');
  const before = cleanup < create || (cleanup === create && runs[create].indexOf('-X DELETE') < runs[create].indexOf('gh release create'));
  assert.ok(before, 'old releases of this tag are deleted before the draft');
});
