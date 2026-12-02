import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { createUpdater, waitingText, type UpdateState } from '../../shell/updater.ts';
import type { IdleProbe } from '../../shell/idle.ts';

function setup(probe: IdleProbe, beforeInstall?: () => Promise<void>) {
  const au = Object.assign(new EventEmitter(), {
    autoDownload: false,
    autoInstallOnAppQuit: true,
    installs: 0,
    checks: 0,
    checkForUpdates: async () => {
      au.checks++;
    },
    quitArgs: [] as unknown[],
    quitAndInstall: (...args: unknown[]) => {
      au.installs++;
      au.quitArgs = args;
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
    beforeInstall,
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

test('installs silently and forces the app to run afterwards', async () => {
  const { au } = setup(async () => ({ busy: false }));
  au.emit('update-downloaded');
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(au.quitArgs, [true, true]);
});

test('quitAndInstall throwing resets the install guard and reports the error', async () => {
  const { au, states, updater } = setup(async () => ({ busy: false }));
  let fail = true;
  au.quitAndInstall = (...args: unknown[]) => {
    au.quitArgs = args;
    if (fail) throw new Error('installer missing');
    au.installs++;
  };
  au.emit('update-downloaded');
  await new Promise((r) => setImmediate(r));
  assert.equal(states.at(-1), 'error');
  assert.equal(updater.lastError(), 'installer missing');
  fail = false;
  assert.equal(await updater.installIfIdle(), true, 'a later try is not blocked by a stuck flag');
  assert.equal(au.installs, 1);
});

test('an error event while installing also resets the guard', async () => {
  const { au, states, updater } = setup(async () => ({ busy: false }));
  au.emit('update-downloaded');
  await new Promise((r) => setImmediate(r));
  assert.equal(au.installs, 1);
  au.emit('error', new Error('could not start installer'));
  assert.equal(states.at(-1), 'error');
  assert.equal(await updater.installIfIdle(), true);
  assert.equal(au.installs, 2);
});

test('keeps release notes from string, array and null update info', () => {
  const { au, updater } = setup(async () => ({ busy: true, reason: 'live' }));
  assert.equal(updater.releaseNotes(), '');
  au.emit('update-available', { releaseNotes: 'Fixed the tray' });
  assert.equal(updater.releaseNotes(), 'Fixed the tray');
  au.emit('update-available', { releaseNotes: [{ version: '0.2.0', note: 'One' }, { version: '0.1.1', note: 'Two' }] });
  assert.equal(updater.releaseNotes(), '0.2.0\nOne\n\n0.1.1\nTwo');
  au.emit('update-downloaded', { releaseNotes: '<p>Hello <b>there</b></p>' });
  assert.equal(updater.releaseNotes(), 'Hello there');
  au.emit('update-available', { releaseNotes: null });
  assert.equal(updater.releaseNotes(), '');
});

test('beforeInstall resolves first, then quitAndInstall runs', async () => {
  const order: string[] = [];
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  const { au, updater } = setup(async () => ({ busy: false }), async () => {
    order.push('before-start');
    await gate;
    order.push('before-done');
  });
  au.quitAndInstall = () => {
    order.push('install');
  };
  au.emit('update-downloaded');
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(order, ['before-start'], 'install waits for beforeInstall');
  release();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(order, ['before-start', 'before-done', 'install']);
  assert.equal(updater.getState(), 'ready');
});

test('a failing beforeInstall does not block the install', async () => {
  const { au } = setup(async () => ({ busy: false }), async () => {
    throw new Error('stop failed');
  });
  au.emit('update-downloaded');
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.equal(au.installs, 1);
});

test('waitingText names the real reason the update waits', () => {
  assert.equal(waitingText('live'), 'Update ready, installs after the stream');
  assert.equal(waitingText('clip job'), 'Update ready, installs when the clip job is done');
  assert.equal(waitingText('setup install'), 'Update ready, installs when the setup install is done');
  assert.equal(waitingText('something else'), 'Update ready, installs when the app is idle');
  assert.equal(waitingText(''), 'Update ready, installs when the app is idle');
});

test('a waiting update notifies again when the busy reason changes (the tray text follows)', async () => {
  let reason = 'live';
  const { au, states, updater } = setup(async () => ({ busy: true, reason }));
  au.emit('update-downloaded');
  await new Promise((r) => setImmediate(r));
  const before = states.filter((s) => s === 'waiting').length;
  reason = 'clip job';
  await updater.installIfIdle();
  assert.equal(updater.lastBusyReason(), 'clip job');
  assert.equal(states.filter((s) => s === 'waiting').length, before + 1);
});
