import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const script = join(root, 'tools', 'user-path.ps1');
const skip = process.platform === 'win32' ? false : 'Windows only';

// Never touches the real user PATH: every call works on a scratch key under HKCU:\Software with -NoBroadcast.
const KEY = `HKCU:\\Software\\StreamAppPathTest-${process.pid}`;
const ps = (command: string) => spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', command], { encoding: 'utf8' });
const run = (action: string, dir: string) => ps(`& '${script}' -Action ${action} -Dir '${dir}' -Key '${KEY}' -NoBroadcast; exit $LASTEXITCODE`);
const read = () => ps(`(Get-Item -LiteralPath '${KEY}').GetValue('Path','',[Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)`).stdout.trim();
const kind = () => ps(`(Get-Item -LiteralPath '${KEY}').GetValueKind('Path')`).stdout.trim();
const cleanup = () => ps(`Remove-Item -LiteralPath '${KEY}' -Recurse -Force -ErrorAction SilentlyContinue`);

test('user-path add/remove: appends once, keeps %VARS% and the ExpandString type, removes only its own entry', { skip }, () => {
  try {
    ps(`New-Item -Path '${KEY}' -Force | Out-Null; Set-ItemProperty -LiteralPath '${KEY}' -Name Path -Value '%USERPROFILE%\\bin;C:\\Other' -Type ExpandString`);
    const dir = 'C:\\Users\\w\\AppData\\Local\\Programs\\App\\resources\\tools';
    assert.equal(run('add', dir).status, 0);
    assert.equal(read(), `%USERPROFILE%\\bin;C:\\Other;${dir}`);
    assert.equal(kind(), 'ExpandString');
    assert.equal(run('add', dir.toUpperCase() + '\\').status, 0);
    assert.equal(read(), `%USERPROFILE%\\bin;C:\\Other;${dir}`, 'adding again (case/trailing slash differ) changes nothing');
    assert.equal(run('remove', dir).status, 0);
    assert.equal(read(), '%USERPROFILE%\\bin;C:\\Other');
    assert.equal(kind(), 'ExpandString');
    assert.equal(run('remove', dir).status, 0, 'removing what is not there is fine');
    assert.equal(read(), '%USERPROFILE%\\bin;C:\\Other');
  } finally {
    cleanup();
  }
});

test('user-path add works when the user has no Path value yet', { skip }, () => {
  try {
    ps(`New-Item -Path '${KEY}' -Force | Out-Null`);
    assert.equal(run('add', 'C:\\t').status, 0);
    assert.equal(read(), 'C:\\t');
  } finally {
    cleanup();
  }
});
