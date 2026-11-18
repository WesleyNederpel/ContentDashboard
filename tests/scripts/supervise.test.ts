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
  pid: number | undefined = 100;
  killed = 0;
  sent: unknown[] = [];
  kill(): boolean {
    this.killed++;
    return true;
  }
  send(m: unknown): boolean {
    this.sent.push(m);
    return true;
  }
}

const tick = () => new Promise<void>((r) => setImmediate(r));

function harness(probeResults: boolean[] = []) {
  let clock = 0;
  const children: FakeChild[] = [];
  const timers: Array<{ fn: () => void; ms: number; cleared: boolean }> = [];
  const logs: Array<{ level: string; msg: string; meta?: Record<string, unknown> }> = [];
  let stopped = 0;
  let probes = 0;
  const sup = createSupervisor({
    spawn: () => {
      const c = new FakeChild();
      children.push(c);
      return c;
    },
    probe: async () => probeResults[probes++] ?? false,
    now: () => clock,
    setTimer: (fn, ms) => {
      const t = { fn, ms, cleared: false };
      timers.push(t);
      return t;
    },
    clearTimer: (h) => {
      (h as { cleared: boolean }).cleared = true;
    },
    log: {
      info: () => {},
      warn: (msg, meta) => logs.push({ level: 'warn', msg, meta }),
      error: (msg, meta) => logs.push({ level: 'error', msg, meta }),
    },
    onStopped: () => stopped++,
  });
  return { sup, children, timers, logs, advance: (ms: number) => (clock += ms), stopped: () => stopped, probes: () => probes };
}

test('supervisor restarts the child after the policy delay and logs it', async () => {
  const h = harness();
  h.sup.start();
  await tick();
  assert.equal(h.children.length, 1);
  h.advance(2_000);
  h.children[0]!.emit('exit', 1, null);
  assert.equal(h.timers[0]!.ms, 5_000);
  assert.equal(h.logs[0]!.meta?.restartInMs, 5_000);
  h.timers[0]!.fn();
  await tick();
  assert.equal(h.children.length, 2);
  h.children[1]!.emit('exit', 1, null);
  assert.equal(h.timers[1]!.ms, 10_000);
});

test('an error without pid (spawn failure) is a terminal exit, handled once', async () => {
  const h = harness();
  h.sup.start();
  await tick();
  h.children[0]!.pid = undefined;
  h.children[0]!.emit('error', new Error('ENOENT'));
  h.children[0]!.emit('exit', null, null);
  assert.equal(h.timers.length, 1);
});

test('an error with a pid (failed kill/send) does not restart or finish; the exit does', async () => {
  const h = harness();
  h.sup.start();
  await tick();
  h.children[0]!.emit('error', new Error('kill failed'));
  assert.equal(h.timers.length, 0);
  assert.equal(h.children.length, 1);
  h.sup.stop();
  h.children[0]!.emit('error', new Error('send failed'));
  assert.equal(h.stopped(), 0);
  h.children[0]!.emit('exit', 0, null);
  assert.equal(h.stopped(), 1);
});

test('does not spawn while an app already answers; warns once per streak and re-probes with backoff', async () => {
  const h = harness([true, true, true, false]);
  h.sup.start();
  await tick();
  assert.equal(h.children.length, 0);
  assert.equal(h.timers[0]!.ms, 5_000);
  h.timers[0]!.fn();
  await tick();
  assert.equal(h.timers[1]!.ms, 10_000);
  h.timers[1]!.fn();
  await tick();
  assert.equal(h.timers[2]!.ms, 20_000);
  assert.equal(h.logs.filter((l) => l.level === 'warn').length, 1);
  h.timers[2]!.fn();
  await tick();
  assert.equal(h.children.length, 1);
  assert.equal(h.probes(), 4);
});

test('stop sends a shutdown message, does not restart, finishes on exit', async () => {
  const h = harness();
  h.sup.start();
  await tick();
  h.sup.stop();
  assert.deepEqual(h.children[0]!.sent, [{ type: 'shutdown' }]);
  assert.equal(h.children[0]!.killed, 0);
  h.children[0]!.emit('exit', 0, null);
  assert.equal(h.stopped(), 1);
  assert.equal(h.children.length, 1);
});

test('stop hard-kills after 5 s when the child does not exit', async () => {
  const h = harness();
  h.sup.start();
  await tick();
  h.sup.stop();
  const grace = h.timers.at(-1)!;
  assert.equal(grace.ms, 5_000);
  grace.fn();
  assert.equal(h.children[0]!.killed, 1);
  h.children[0]!.emit('exit', null, 'SIGTERM');
  assert.equal(h.stopped(), 1);
});

test('stop called twice sends one shutdown and finishes once', async () => {
  const h = harness();
  h.sup.start();
  await tick();
  h.sup.stop();
  h.sup.stop();
  assert.equal(h.children[0]!.sent.length, 1);
  h.children[0]!.emit('exit', 0, null);
  assert.equal(h.stopped(), 1);
});

test('stop during the restart wait cancels the timer and finishes', async () => {
  const h = harness();
  h.sup.start();
  await tick();
  h.children[0]!.emit('exit', 1, null);
  h.sup.stop();
  assert.equal(h.timers[0]!.cleared, true);
  assert.equal(h.stopped(), 1);
  assert.equal(h.children.length, 1);
});

test('stop during a probe finishes without spawning', async () => {
  const h = harness();
  h.sup.start();
  h.sup.stop();
  await tick();
  assert.equal(h.children.length, 0);
  assert.equal(h.stopped(), 1);
});
