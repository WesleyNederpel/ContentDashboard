import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSerialQueue } from '../../shell/serial-queue.ts';

test('jobs never overlap: the second starts after the first has finished', async () => {
  const log: string[] = [];
  const q = createSerialQueue(() => {});
  let release!: () => void;
  const first = q.run(async () => {
    log.push('a start');
    await new Promise<void>((r) => (release = r));
    log.push('a end');
  });
  const second = q.run(async () => void log.push('b'));
  await Promise.resolve();
  assert.deepEqual(log, ['a start']);
  release();
  await Promise.all([first, second]);
  assert.deepEqual(log, ['a start', 'a end', 'b']);
});

test('a failing job is reported and does not stop the queue', async () => {
  const errors: unknown[] = [];
  const ran: string[] = [];
  const q = createSerialQueue((e) => errors.push(e));
  await q.run(async () => {
    throw new Error('boom');
  });
  await q.run(async () => void ran.push('next'));
  assert.equal((errors[0] as Error).message, 'boom');
  assert.deepEqual(ran, ['next']);
});
