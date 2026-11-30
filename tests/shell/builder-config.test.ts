import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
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

test('the clip engine ships as extraResources (outside the asar), without its tests or bytecode', () => {
  const clip = config.extraResources.find((r: { from: string }) => r.from === 'engines/clip');
  assert.ok(clip, 'engines/clip is an extraResources entry');
  assert.equal(clip.to, 'engines/clip');
  assert.ok(clip.filter.includes('**/*'));
  assert.ok(clip.filter.includes('!tests/**'));
  assert.ok(clip.filter.includes('!**/__pycache__/**'));
  assert.ok(clip.filter.includes('!**/*.pyc'));
});

test('tools/ ships next to the engines (resources/tools holds ce.cmd) and the installer puts that folder on the user PATH', () => {
  const tools = config.extraResources.find((r: { from: string }) => r.from === 'tools');
  assert.ok(tools, 'tools is an extraResources entry');
  assert.equal(tools.to, 'tools');
  assert.equal(tools.filter, undefined, 'no filter: ce.py, ce.cmd and user-path.ps1 all ship');
  assert.ok(existsSync(join(root, 'tools', 'ce.py')), 'tools/ce.py (the pipe-safe launcher) is in the folder that ships');
  assert.equal(config.nsis.include, 'build/installer.nsh');
  const nsh = readFileSync(join(root, 'build', 'installer.nsh'), 'utf8');
  assert.match(nsh, /!macro customInstall[\s\S]*user-path\.ps1[\s\S]*-Action add[\s\S]*resources\\tools[\s\S]*!macroend/);
  assert.match(nsh, /!macro customUnInstall[\s\S]*user-path\.ps1[\s\S]*-Action remove[\s\S]*resources\\tools[\s\S]*!macroend/);
  // A failed user-path.ps1 must not vanish: the exit code is popped and shown in the install log when it is not 0.
  for (const macro of ['customInstall', 'customUnInstall']) {
    const body = nsh.match(new RegExp(String.raw`!macro ${macro}[\s\S]*?!macroend`))![0];
    assert.match(body, /nsExec::Exec[\s\S]*Pop \$0/, macro);
    assert.match(body, /StrCmp \$0 "0" \+2[\s\S]*DetailPrint[\s\S]*\$0/, `${macro} reports a non-zero result`);
  }
  assert.ok(!/setx/i.test(nsh), 'setx would truncate PATH at 1024 characters');
  assert.ok(!/HKLM|HKEY_LOCAL_MACHINE|machine/i.test(nsh), 'the user PATH only, never the machine PATH');
});

test('ce.cmd reads clipData from the settings file of this app (userData is named after productName)', () => {
  const ce = readFileSync(join(root, 'tools', 'ce.cmd'), 'utf8');
  assert.ok(ce.includes(`%APPDATA%\\${pkg.productName}\\settings.json`), 'same userData folder as app.getPath(userData)');
  assert.ok(ce.includes('clipData'));
  assert.ok(ce.includes('PYTHONPYCACHEPREFIX'));
});
