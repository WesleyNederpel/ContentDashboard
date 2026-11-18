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
