import { test } from 'node:test';
import assert from 'node:assert/strict';
import { canInstallNow } from '../../shell/idle.ts';

test('no probes: ok', async () => {
  assert.deepEqual(await canInstallNow([]), { ok: true });
});

test('a busy probe blocks with its reason', async () => {
  const r = await canInstallNow([async () => ({ busy: false }), async () => ({ busy: true, reason: 'live' })]);
  assert.deepEqual(r, { ok: false, reason: 'live' });
});

test('first busy probe wins its reason', async () => {
  const r = await canInstallNow([
    async () => ({ busy: true, reason: 'first' }),
    async () => ({ busy: true, reason: 'second' }),
  ]);
  assert.deepEqual(r, { ok: false, reason: 'first' });
});

test('a throwing probe counts as busy with reason unknown', async () => {
  const r = await canInstallNow([
    async () => {
      throw new Error('boom');
    },
  ]);
  assert.deepEqual(r, { ok: false, reason: 'unknown' });
});

test('busy probe without reason falls back to unknown', async () => {
  assert.deepEqual(await canInstallNow([async () => ({ busy: true })]), { ok: false, reason: 'unknown' });
});
