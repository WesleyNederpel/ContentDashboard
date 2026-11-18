import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { RestartPolicy, createSupervisor, type ChildLike } from '../../scripts/supervise-policy.ts';

const MIN = 60_000;

test('restart delay starts at 5 s, doubles per consecutive crash and caps at 60 s', () => {
  const p = new RestartPolicy();
  const delays = [1, 2, 3, 4, 5, 6].map(() => p.onExit(1_000));
  assert.deepEqual(delays, [5_000, 10_000, 20_000, 40_000, 60_000, 60_000]);
});

test('restart delay resets to 5 s after 10 minutes of uptime', () => {
  const p = new RestartPolicy();
  p.onExit(1_000);
  p.onExit(1_000);
  assert.equal(p.onExit(10 * MIN - 1), 20_000);
  assert.equal(p.onExit(10 * MIN), 5_000);
  assert.equal(p.onExit(1_000), 10_000);
});

class FakeChild extends EventEmitter implements ChildLike {
  signals: Array<NodeJS.Signals | undefined> = [];
  kill(signal?: NodeJS.Signals): boolean {
    this.signals.push(signal);
    return true;
  }
}

function harness() {
  let clock = 0;
  const children: FakeChild[] = [];
  const timers: Array<{ fn: () => void; ms: number; cleared: boolean }> = [];
  const logs: Array<{ msg: string; meta?: Record<string, unknown> }> = [];
  let stopped = 0;
  const sup = createSupervisor({
    spawn: () => {
      const c = new FakeChild();
      children.push(c);
      return c;
    },
    now: () => clock,
    setTimer: (fn, ms) => {
      const t = { fn, ms, cleared: false };
      timers.push(t);
      return t;
    },
    clearTimer: (h) => {
      (h as { cleared: boolean }).cleared = true;
    },
    log: { info: () => {}, error: (msg, meta) => logs.push({ msg, meta }) },
    onStopped: () => stopped++,
  });
  return { sup, children, timers, logs, advance: (ms: number) => (clock += ms), stopped: () => stopped };
}

test('supervisor restarts the child after the policy delay and logs it', () => {
  const h = harness();
  h.sup.start();
  assert.equal(h.children.length, 1);
  h.advance(2_000);
  h.children[0]!.emit('exit', 1, null);
  assert.equal(h.timers[0]!.ms, 5_000);
  assert.equal(h.logs.length, 1);
  assert.equal(h.logs[0]!.meta?.restartInMs, 5_000);
  h.timers[0]!.fn();
  assert.equal(h.children.length, 2);
  h.children[1]!.emit('exit', 1, null);
  assert.equal(h.timers[1]!.ms, 10_000);
});

test('supervisor treats a spawn error like an exit, once', () => {
  const h = harness();
  h.sup.start();
  h.children[0]!.emit('error', new Error('boom'));
  h.children[0]!.emit('exit', null, null);
  assert.equal(h.timers.length, 1);
});

test('stop forwards the signal to the child and does not restart', () => {
  const h = harness();
  h.sup.start();
  h.sup.stop('SIGTERM');
  assert.deepEqual(h.children[0]!.signals, ['SIGTERM']);
  h.children[0]!.emit('exit', 0, 'SIGTERM');
  assert.equal(h.timers.length, 0);
  assert.equal(h.stopped(), 1);
});

test('stop during the restart wait cancels the timer and finishes', () => {
  const h = harness();
  h.sup.start();
  h.children[0]!.emit('exit', 1, null);
  h.sup.stop('SIGINT');
  assert.equal(h.timers[0]!.cleared, true);
  assert.equal(h.stopped(), 1);
  assert.equal(h.children.length, 1);
});
