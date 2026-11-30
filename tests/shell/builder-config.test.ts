import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse } from 'yaml';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const raw = readFileSync(join(root, 'electron-builder.yml'), 'utf8');
const config = parse(raw);
const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'));

test('installer config identifies the app and installs per user', () => {
  assert.equal(config.appId, 'nl.wesleynederpel.streamapp');
  assert.equal(config.nsis.oneClick, true);
  assert.equal(config.nsis.perMachine, false);
    assert.equal(config.nsis.artifactName, 'WesleyNederpel-Stream-App-Setup-${version}.${ext}');
  assert.equal(config.win.target, 'nsis');
  assert.equal(config.win.icon, 'assets/icon.ico');
  assert.equal(config.directories.output, 'dist');
});

test('builds are unsigned by design', () => {
  assert.ok(!/publisherName/i.test(raw), 'no publisherName anywhere');
  assert.ok(!/certificate|signtool|signingHash/i.test(raw), 'no signing config');
});

test('releases publish to GitHub with the owner taken from package.json', () => {
  assert.deepEqual(config.publish, [{ provider: 'github', releaseType: 'release' }]);
  assert.equal(pkg.repository.url, 'https://github.com/WesleyNederpel/ContentDashboard.git');
});

test('the live engine bundle and web files are unpacked from the asar so a child Node can read them', () => {
  assert.ok(config.asarUnpack.includes('out/engines/**'));
  assert.ok(!('electronFuses' in config) || config.electronFuses.runAsNode !== false, 'RunAsNode fuse stays enabled');
});

test('only the build output is packaged, and ws is bundled so it is a dev dependency', () => {
  assert.deepEqual(config.files, ['out/**', 'package.json']);
  assert.ok(!('ws' in pkg.dependencies), 'ws is bundled into main.mjs');
  assert.ok('ws' in pkg.devDependencies);
});
