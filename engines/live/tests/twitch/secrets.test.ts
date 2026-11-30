import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { spawn } from 'node:child_process';
import {
  SecretStore,
  createDpapiProtector,
  saveSetupSecrets,
  dpapiProtector,
  type Protector,
} from '../../src/twitch/secrets.ts';

const base64Protector: Protector = {
  async protect(plain) {
    return Buffer.from(Buffer.from(plain, 'utf8').toString('base64'), 'utf8');
  },
  async unprotect(data) {
    return Buffer.from(data.toString('utf8'), 'base64').toString('utf8');
  },
};

type FakeChild = EventEmitter & { stdin: unknown; stdout: EventEmitter; stderr: EventEmitter };

function fakeChild(onStdin: (data: string, child: FakeChild) => void): FakeChild {
  const child = new EventEmitter() as FakeChild;
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.stdin = {
    end(data: string) {
      setImmediate(() => onStdin(data, child));
    },
    on() {},
  };
  return child;
}

test('SecretStore round-trips through the protector and the file holds no readable secret', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'sec-store-'));
  try {
    const path = join(dir, 'nested', 'secrets.bin');
    const store = new SecretStore(path, base64Protector);
    assert.equal(await store.load(), null);
    const secrets = { clientId: 'cid-123', clientSecret: 'super-secret-value', refreshToken: 'rt-1' };
    await store.save(secrets);
    assert.deepEqual(await store.load(), secrets);
    const raw = readFileSync(path).toString('utf8');
    assert.ok(!raw.includes('super-secret-value'));
    assert.ok(!raw.includes('rt-1'));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('dpapi protector passes the secret via stdin, never in spawn arguments', async () => {
  const calls: { cmd: string; args: readonly string[] }[] = [];
  const stdinChunks: string[] = [];
  const fakeSpawn = ((cmd: string, args: readonly string[]) => {
    calls.push({ cmd, args });
    return fakeChild((data, child) => {
      stdinChunks.push(data);
      child.stdout.emit('data', Buffer.from(Buffer.from('ENC').toString('base64')));
      child.emit('close', 0);
    });
  }) as unknown as typeof spawn;

  const protector = createDpapiProtector(fakeSpawn);
  const out = await protector.protect('top-secret-text');
  assert.equal(out.toString('utf8'), 'ENC');
  assert.equal(calls.length, 1);
  const argv = [calls[0]!.cmd, ...calls[0]!.args].join(' ');
  assert.ok(!argv.includes('top-secret-text'));
  assert.ok(!argv.includes(Buffer.from('top-secret-text').toString('base64')));
  assert.equal(stdinChunks.length, 1);
  assert.equal(Buffer.from(stdinChunks[0]!, 'base64').toString('utf8'), 'top-secret-text');
});

test('dpapi protector rejects when PowerShell fails, without leaking the input', async () => {
  const fakeSpawn = (() => fakeChild((_d, child) => child.emit('close', 1))) as unknown as typeof spawn;
  await assert.rejects(createDpapiProtector(fakeSpawn).protect('leaky-secret'), (e: Error) => {
    assert.ok(!e.message.includes('leaky-secret'));
    return true;
  });
});

test('dpapiProtector round-trips on Windows', { skip: process.platform !== 'win32' }, async () => {
  const enc = await dpapiProtector.protect('round-trip-secret');
  assert.ok(!enc.toString('utf8').includes('round-trip-secret'));
  assert.equal(await dpapiProtector.unprotect(enc), 'round-trip-secret');
});

test('SecretStore.save writes a temp file and renames it over secrets.bin (atomic)', async () => {
  const ops: string[] = [];
  const store = new SecretStore('C:/data/secrets.bin', base64Protector, {
    async mkdir(p) {
      ops.push(`mkdir ${p}`);
    },
    async writeFile(p) {
      ops.push(`write ${p}`);
    },
    async rename(from, to) {
      ops.push(`rename ${from} -> ${to}`);
    },
  });
  await store.save({ clientId: 'c', clientSecret: 's' });
  assert.deepEqual(ops, ['mkdir C:/data', 'write C:/data/secrets.bin.tmp', 'rename C:/data/secrets.bin.tmp -> C:/data/secrets.bin']);
});

test('SecretStore.save on disk leaves no temp file and replaces the old content', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'sec-atomic-'));
  try {
    const path = join(dir, 'secrets.bin');
    const store = new SecretStore(path, base64Protector);
    await store.save({ clientId: 'a', clientSecret: 'x' });
    await store.save({ clientId: 'b', clientSecret: 'y' });
    assert.deepEqual(await store.load(), { clientId: 'b', clientSecret: 'y' });
    assert.throws(() => readFileSync(path + '.tmp'));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('saveSetupSecrets overwrites an unreadable secrets.bin with a Dutch warning', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'sec-setup-'));
  try {
    const path = join(dir, 'secrets.bin');
    await new SecretStore(path, base64Protector).save({ clientId: 'old', clientSecret: 'old-secret', refreshToken: 'rt' });
    let broken = true;
    const flaky: Protector = {
      protect: (p) => base64Protector.protect(p),
      async unprotect(d) {
        if (broken) throw new Error('DPAPI: PowerShell exited with code 1');
        return base64Protector.unprotect(d);
      },
    };
    const warnings: string[] = [];
    const store = new SecretStore(path, flaky);
    await saveSetupSecrets(store, 'new', 'new-secret', (m) => warnings.push(m));
    assert.equal(warnings.length, 1);
    assert.match(warnings[0]!, /secrets\.bin kon niet worden gelezen/);
    assert.ok(!warnings[0]!.includes('old-secret'));
    broken = false;
    assert.deepEqual(await store.load(), { clientId: 'new', clientSecret: 'new-secret' });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('saveSetupSecrets keeps tokens only when the client ID is unchanged', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'sec-setup-'));
  try {
    const store = new SecretStore(join(dir, 'secrets.bin'), base64Protector);
    const warn = () => assert.fail('no warning expected');
    const full = { clientId: 'c1', clientSecret: 's1', accessToken: 'at', refreshToken: 'rt', userId: '1', login: 'l' };
    await store.save(full);
    await saveSetupSecrets(store, 'c1', 's2', warn);
    assert.deepEqual(await store.load(), { ...full, clientSecret: 's2' });
    await saveSetupSecrets(store, 'c2', 's3', warn);
    assert.deepEqual(await store.load(), { clientId: 'c2', clientSecret: 's3' });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
