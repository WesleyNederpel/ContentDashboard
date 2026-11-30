import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { createUpdater, type UpdateState } from '../../shell/updater.ts';
import type { IdleProbe } from '../../shell/idle.ts';

function setup(probe: IdleProbe) {
  const au = Object.assign(new EventEmitter(), {
    autoDownload: false,
    autoInstallOnAppQuit: true,
    installs: 0,
    checks: 0,
    checkForUpdates: async () => {
      au.checks++;
    },
    quitAndInstall: () => {
      au.installs++;
    },
  });
  const timers: { fn: () => void; ms: number; cleared: boolean }[] = [];
  const states: UpdateState[] = [];
  const updater = createUpdater({
    autoUpdater: au,
    probes: [probe],
    setTimer: (fn, ms) => {
      const t = { fn, ms, cleared: false };
      timers.push(t);
      return () => {
        t.cleared = true;
      };
    },
    notify: (s) => states.push(s),
  });
  return { au, timers, states, updater };
}

test('configures the autoUpdater', () => {
  const { au } = setup(async () => ({ busy: false }));
  assert.equal(au.autoDownload, true);
  assert.equal(au.autoInstallOnAppQuit, false);
});

test('downloaded while busy: waiting, no install; installs on the next 60 s tick once idle', async () => {
  let busy = true;
  const { au, timers, states, updater } = setup(async () => ({ busy, reason: 'live' }));
  au.emit('update-downloaded');
  await new Promise((r) => setImmediate(r));
  assert.equal(states.at(-1), 'waiting');
  assert.equal(au.installs, 0);
  const poll = timers.find((t) => t.ms === 60_000 && !t.cleared);
  assert.ok(poll, 'a 60 s poll timer is running');
  poll.fn();
  await new Promise((r) => setImmediate(r));
  assert.equal(au.installs, 0, 'still busy');
  busy = false;
  poll.fn();
  await new Promise((r) => setImmediate(r));
  assert.equal(au.installs, 1);
  assert.ok(poll.cleared);
  assert.equal(updater.getState(), 'ready');
});

test('downloaded while idle installs right away', async () => {
  const { au, states } = setup(async () => ({ busy: false }));
  au.emit('update-downloaded');
  await new Promise((r) => setImmediate(r));
  assert.equal(au.installs, 1);
  assert.equal(states.at(-1), 'ready');
});

test('installIfIdle reports busy reason and returns false', async () => {
  const { au, updater } = setup(async () => ({ busy: true, reason: 'live' }));
  au.emit('update-downloaded');
  assert.equal(await updater.installIfIdle(), false);
  assert.equal(updater.lastBusyReason(), 'live');
  assert.equal(au.installs, 0);
});

test('check and events drive the states; errors are short', async () => {
  const { au, states, updater } = setup(async () => ({ busy: false }));
  await updater.check();
  assert.equal(au.checks, 1);
  assert.deepEqual(states, ['checking']);
  au.emit('update-not-available');
  au.emit('download-progress');
  au.emit('error', new Error('x'.repeat(500)));
  assert.deepEqual(states, ['checking', 'none', 'downloading', 'error']);
  assert.ok(updater.lastError().length <= 120);
});

test('check that throws becomes error state', async () => {
  const { au, states, updater } = setup(async () => ({ busy: false }));
  au.checkForUpdates = async () => {
    throw new Error('offline');
  };
  await updater.check();
  assert.equal(states.at(-1), 'error');
});

test('concurrent installIfIdle calls quit and install only once', async () => {
  const { au, updater } = setup(async () => {
    await new Promise((r) => setImmediate(r));
    return { busy: false };
  });
  au.emit('update-downloaded');
  await Promise.all([updater.installIfIdle(), updater.installIfIdle(), updater.installIfIdle()]);
  await new Promise((r) => setImmediate(r));
  assert.equal(au.installs, 1);
});

test('an error after the download keeps waiting', async () => {
  const { au, states, updater } = setup(async () => ({ busy: true, reason: 'live' }));
  au.emit('update-downloaded');
  await new Promise((r) => setImmediate(r));
  assert.equal(updater.getState(), 'waiting');
  au.emit('error', new Error('late failure'));
  await updater.check();
  assert.equal(updater.getState(), 'waiting');
  assert.equal(states.at(-1), 'waiting');
});
