import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { listen, startup } from '../src/startup.ts';

function steps(listenResult: () => Promise<void>) {
  const calls: string[] = [];
  let releaseAuth: () => void = () => {};
  return {
    calls,
    releaseAuth: () => releaseAuth(),
    steps: {
      listen: async () => {
        calls.push('listen');
        await listenResult();
      },
      initAuth: () => {
        calls.push('initAuth');
        return new Promise<void>((r) => {
          releaseAuth = r;
        });
      },
      startEventSub: () => void calls.push('startEventSub'),
      startValidation: () => {
        calls.push('startValidation');
        return () => calls.push('stopValidation');
      },
    },
  };
}

test('startup listens before touching secrets, then auth, EventSub and hourly validation', async () => {
  const s = steps(async () => {});
  const done = startup(s.steps);
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(s.calls, ['listen', 'initAuth'], 'EventSub waits for auth.init');
  s.releaseAuth();
  const stop = await done;
  assert.deepEqual(s.calls, ['listen', 'initAuth', 'startEventSub', 'startValidation']);
  stop();
  assert.equal(s.calls.at(-1), 'stopValidation');
});

test('a failing listen rejects before auth.init runs', async () => {
  const err = Object.assign(new Error('listen EADDRINUSE'), { code: 'EADDRINUSE' });
  const s = steps(async () => {
    throw err;
  });
  await assert.rejects(startup(s.steps), err);
  assert.deepEqual(s.calls, ['listen']);
});

test('listen rejects with EADDRINUSE when the port is taken', async () => {
  const first: Server = createServer();
  await listen(first, 0, '127.0.0.1');
  const port = (first.address() as AddressInfo).port;
  const second: Server = createServer();
  try {
    await assert.rejects(listen(second, port, '127.0.0.1'), (e: NodeJS.ErrnoException) => e.code === 'EADDRINUSE');
    assert.equal(second.listenerCount('error'), 0, 'no listener left behind');
  } finally {
    await new Promise((r) => first.close(r));
  }
});
