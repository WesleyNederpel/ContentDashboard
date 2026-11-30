import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse } from 'yaml';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const ci = parse(readFileSync(join(root, '.github', 'workflows', 'ci.yml'), 'utf8'));

test('CI runs the clip engine Python tests on windows-latest with Python 3.12, no skips of its own', () => {
  const job = ci.jobs['clip-engine'];
  assert.ok(job, 'a clip-engine job');
  assert.equal(job['runs-on'], 'windows-latest');
  assert.equal(job.defaults.run['working-directory'], 'engines/clip');
  const py = job.steps.find((s: { uses?: string }) => s.uses?.startsWith('actions/setup-python'));
  assert.equal(py.with['python-version'], '3.12');
  const run = job.steps.find((s: { run?: string }) => /unittest/.test(s.run ?? ''));
  assert.ok(run, 'a unittest step');
  assert.match(run.run, /^python -B -m unittest$/, 'plain unittest: no -k / skip filters');
  assert.ok(!('CLIPEDITOR_DATA' in (run.env ?? {})), 'the suite builds its own data root, never a real one');
});

test('the CI requirements file exists and does not ship inside engines/clip', () => {
  assert.ok(existsSync(join(root, '.github', 'clip-ci-requirements.txt')));
  assert.ok(!existsSync(join(root, 'engines', 'clip', 'requirements-ci.txt')));
});

test('CI installs only what the clip tests import at module level (numpy, discord.py); the model and download tools are never imported unmocked', () => {
  const req = readFileSync(join(root, '.github', 'clip-ci-requirements.txt'), 'utf8')
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  assert.deepEqual(req, ['numpy', 'discord.py']);
});
