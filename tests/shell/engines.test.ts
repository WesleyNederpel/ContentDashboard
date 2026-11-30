import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import type { ChildProcess } from 'node:child_process';
import { startEngine, stopAll, type EngineSpec, type EngineStatus } from '../../shell/engines.ts';

class FakeChild extends EventEmitter {
  pid = 123;
  sent: unknown[] = [];
  killed = 0;
  hasIpc = true;
  send(m: unknown): boolean {
    if (!this.hasIpc) throw new Error('no ipc');
    this.sent.push(m);
    return true;
  }
  kill(): boolean {
    this.killed++;
    return true;
  }
}

function setup(initialOwner: 'free' | 'ours' | 'other' = 'free', hasIpc = true, failAtStart = false, extra: Partial<EngineSpec> = {}) {
  const owner = { now: initialOwner, fail: failAtStart };
  const children: FakeChild[] = [];
  let clock = 0;
  const timers: { fn: () => void; ms: number; cleared: boolean }[] = [];
  const changes: EngineStatus[] = [];
  const errors: string[] = [];
  const spec: EngineSpec = {
    name: 'live',
    port: 4790,
    statusUrl: 'http://127.0.0.1:4790/api/status',
    ...extra,
    spawn: () => {
      const c = new FakeChild();
      c.hasIpc = hasIpc;
      children.push(c);
      return c as unknown as ChildProcess;
    },
  };
  const engine = startEngine(spec, {
    portOwner: async () => {
      if (owner.fail) throw new Error('boom');
      return owner.now;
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
    log: { info() {}, warn() {}, error: (m: string) => void errors.push(m) },
    onChange: (s) => changes.push(s),
  });
  const tick = () => new Promise((r) => setImmediate(r));
  const fire = async (ms: number) => {
    const t = timers.find((x) => x.ms === ms && !x.cleared);
    assert.ok(t, `a ${ms} ms timer is pending`);
    t.cleared = true;
    t.fn();
    await tick();
  };
  return { engine, errors, owner, clock: () => clock, children, timers, changes, tick, fire, advance: (ms: number) => (clock += ms) };
}

test('port owned by something else: port_in_use, spawn never called', async () => {
  const s = setup('other');
  await s.tick();
  assert.equal(s.engine.status().state, 'port_in_use');
  assert.equal(s.children.length, 0);
  assert.equal(s.changes.at(-1)?.state, 'port_in_use');
});

test('port already ours at start: port_in_use, old autostart still running', async () => {
  const s = setup('ours');
  await s.tick();
  const st = s.engine.status();
  assert.equal(st.state, 'port_in_use');
  assert.equal(st.reason, 'old autostart still running');
  assert.equal(s.children.length, 0);
});

test('free port: spawns and reports starting, then running once our status url answers', async () => {
  const s = setup('free');
  await s.tick();
  assert.equal(s.children.length, 1);
  assert.equal(s.engine.status().state, 'starting');
  s.owner.now = 'ours';
  await s.fire(1_000);
  assert.equal(s.engine.status().state, 'running');
  assert.equal(s.changes.at(-1)?.state, 'running');
});

test('child exits 5x fast: crashed after the limit, no 6th spawn', async () => {
  const s = setup('free');
  await s.tick();
  for (let i = 0; i < 5; i++) {
    assert.equal(s.children.length, i + 1);
    s.advance(100);
    s.children[i]!.emit('exit', 1, null);
    await s.tick();
    if (i < 4) await s.fire(5_000 * 2 ** i);
  }
  await s.tick();
  assert.equal(s.engine.status().state, 'crashed');
  assert.equal(s.engine.status().reason, 'exited 5 times in a row (code 1)');
  assert.equal(s.children.length, 5);
});

test('crashed reason carries the last engine output line (at most 200 chars) when the spec has one', async () => {
  const s = setup('free', true, false, { lastOutput: () => 'ImportError: ' + 'x'.repeat(300) });
  await s.tick();
  for (let i = 0; i < 5; i++) {
    s.advance(100);
    s.children[i]!.emit('exit', 1, null);
    await s.tick();
    if (i < 4) await s.fire(5_000 * 2 ** i);
  }
  const reason = s.engine.status().reason ?? '';
  assert.match(reason, /^exited 5 times in a row \(code 1\): ImportError: x+$/);
  assert.ok(reason.length <= 'exited 5 times in a row (code 1): '.length + 200);
});

test('port ours at start: the spec may name its own message (clip)', async () => {
  const s = setup('ours', true, false, { takenByUs: 'another clip engine is already running' });
  await s.tick();
  assert.equal(s.engine.status().reason, 'another clip engine is already running');
});

test('a stable run (>= 10 min) resets the fast-exit count', async () => {
  const s = setup('free');
  await s.tick();
  for (let i = 0; i < 4; i++) {
    s.advance(100);
    s.children[i]!.emit('exit', 1, null);
    await s.tick();
    await s.fire(5_000 * 2 ** i);
  }
  assert.equal(s.children.length, 5);
  s.advance(10 * 60_000);
  s.children[4]!.emit('exit', 1, null);
  await s.tick();
  assert.notEqual(s.engine.status().state, 'crashed');
  // four more fast exits are still under the limit; the fifth crashes
  let delay = 5_000;
  for (let i = 5; i < 9; i++) {
    await s.fire(delay);
    assert.equal(s.children.length, i + 1);
    s.advance(100);
    s.children[i]!.emit('exit', 1, null);
    await s.tick();
    assert.notEqual(s.engine.status().state, 'crashed', `exit ${i}`);
    delay = Math.min(delay * 2, 60_000);
  }
  await s.fire(60_000);
  s.advance(100);
  s.children[9]!.emit('exit', 1, null);
  await s.tick();
  assert.equal(s.engine.status().state, 'crashed');
});

test('port taken after a restart: port_in_use with the initial reasons, starting again once free', async () => {
  const s = setup('free');
  await s.tick();
  s.advance(100);
  s.children[0]!.emit('exit', 1, null);
  await s.tick();
  s.owner.now = 'other';
  await s.fire(5_000);
  assert.equal(s.engine.status().state, 'port_in_use');
  assert.match(s.engine.status().reason ?? '', /another program/);
  s.owner.now = 'ours';
  await s.fire(s.timers.filter((t) => !t.cleared).at(-1)!.ms);
  assert.equal(s.engine.status().reason, 'old autostart still running');
  s.owner.now = 'free';
  await s.fire(s.timers.filter((t) => !t.cleared).at(-1)!.ms);
  assert.equal(s.children.length, 2);
  assert.equal(s.engine.status().state, 'starting');
});

test('portOwner rejecting during the ready poll is not an unhandled rejection', async () => {
  const s = setup('free');
  await s.tick();
  s.owner.fail = true;
  await s.fire(1_000);
  await s.tick();
  assert.equal(s.engine.status().state, 'starting');
  s.owner.fail = false;
  s.owner.now = 'ours';
  await s.fire(1_000);
  assert.equal(s.engine.status().state, 'running');
});

test('portOwner rejecting at start: retries, never port_in_use, spawns once the check works', async () => {
  const s = setup('free', true, true);
  await s.tick();
  assert.equal(s.children.length, 0);
  assert.notEqual(s.engine.status().state, 'port_in_use');
  assert.match(s.engine.status().reason ?? '', /port check failed/);
  s.owner.fail = false;
  await s.fire(5_000);
  assert.equal(s.children.length, 1);
});

test('stop() sends {type:stop}, force-kills after 10 s if still alive', async () => {
  const s = setup('free');
  await s.tick();
  const c = s.children[0]!;
  let resolved = false;
  const p = s.engine.stop().then(() => (resolved = true));
  await s.tick();
  assert.deepEqual(c.sent, [{ type: 'stop' }]);
  assert.equal(c.killed, 0);
  assert.equal(resolved, false);
  await s.fire(10_000);
  assert.equal(c.killed, 1);
  c.emit('exit', null, 'SIGTERM');
  await p;
  assert.equal(s.engine.status().state, 'off');
  await s.tick();
  assert.equal(s.children.length, 1, 'no restart after stop');
});

test('stop() when the child exits gracefully: resolves without killing', async () => {
  const s = setup('free');
  await s.tick();
  const c = s.children[0]!;
  const p = s.engine.stop();
  await s.tick();
  c.emit('exit', 0, null);
  await p;
  assert.equal(c.killed, 0);
  assert.equal(s.engine.status().state, 'off');
  assert.deepEqual(s.errors, [], 'a requested stop is not logged as a crash/restart');
});

test('stop() on a child without an IPC channel: force kill after 10 s', async () => {
  const s = setup('free', false);
  await s.tick();
  const c = s.children[0]!;
  const p = s.engine.stop();
  await s.tick();
  assert.equal(c.killed, 0);
  await s.fire(10_000);
  assert.equal(c.killed, 1);
  c.emit('exit', null, 'SIGTERM');
  await p;
});

test('stop() while waiting for a restart: resolves, never spawns again', async () => {
  const s = setup('free');
  await s.tick();
  s.advance(100);
  s.children[0]!.emit('exit', 1, null);
  await s.tick();
  await s.engine.stop();
  assert.equal(s.children.length, 1);
  assert.equal(s.engine.status().state, 'off');
});

test('missing runtime (spawn error ENOENT): missing_runtime, no restart loop', async () => {
  const s = setup('free');
  await s.tick();
  const err = Object.assign(new Error('spawn python ENOENT'), { code: 'ENOENT' });
  s.children[0]!.pid = undefined as unknown as number;
  s.children[0]!.emit('error', err);
  await s.tick();
  assert.equal(s.engine.status().state, 'missing_runtime');
  assert.equal(s.children.length, 1);
});

const settles = (p: Promise<void>) =>
  Promise.race([p.then(() => 'resolved'), new Promise((r) => setTimeout(() => r('hung'), 200))]);

test('stop() while port_in_use after a restart: resolves, off, no restart timer left', async () => {
  const s = setup('free');
  await s.tick();
  s.advance(100);
  s.children[0]!.emit('exit', 1, null);
  await s.tick();
  s.owner.now = 'other';
  await s.fire(5_000);
  assert.equal(s.engine.status().state, 'port_in_use');
  assert.equal(await settles(s.engine.stop()), 'resolved');
  assert.equal(s.engine.status().state, 'off');
  assert.equal(s.timers.filter((t) => !t.cleared).length, 0);
  assert.equal(s.children.length, 1);
});

test('stop() after crashed and the supervisor has ended: still resolves, keeps crashed', async () => {
  const s = setup('free');
  await s.tick();
  for (let i = 0; i < 5; i++) {
    s.advance(100);
    s.children[i]!.emit('exit', 1, null);
    await s.tick();
    if (i < 4) await s.fire(5_000 * 2 ** i);
  }
  // Let the supervisor's last restart timer run: its probe sees giveUp and ends the supervisor.
  await s.fire(s.timers.filter((t) => !t.cleared).at(-1)!.ms);
  await s.tick();
  assert.equal(await settles(s.engine.stop()), 'resolved');
  assert.equal(s.engine.status().state, 'crashed');
});

test('stopAll resolves when every engine stopped, without waiting for the timer', async () => {
  const timers: { fn: () => void; ms: number }[] = [];
  const stopped: string[] = [];
  const engines = ['a', 'b'].map((n) => ({ status: () => ({ name: 'live' as const, state: 'off' as const }), stop: async () => void stopped.push(n) }));
  await stopAll(engines, 15_000, (fn, ms) => (timers.push({ fn, ms }), 0));
  assert.deepEqual(stopped, ['a', 'b']);
  assert.equal(timers[0]!.ms, 15_000);
});

test('stopAll still finishes after the timeout when a stop never resolves', async () => {
  let fire!: () => void;
  const engines = [{ status: () => ({ name: 'live' as const, state: 'running' as const }), stop: () => new Promise<void>(() => {}) }];
  const done = stopAll(engines, 15_000, (fn) => ((fire = fn), 0));
  let finished = false;
  void done.then(() => (finished = true));
  await new Promise((r) => setImmediate(r));
  assert.equal(finished, false);
  fire();
  await done;
  assert.equal(finished, true);
});

test('stopAll survives a stop that rejects', async () => {
  const engines = [{ status: () => ({ name: 'live' as const, state: 'running' as const }), stop: () => Promise.reject(new Error('x')) }];
  await stopAll(engines, 15_000, () => 0);
});

test('a spec with its own stop/forceKill: graceful stop uses stop(child), force uses forceKill(child), no IPC message and no child.kill', async () => {
  const calls: string[] = [];
  const s = setup('free', true, false, {
    stop: () => void calls.push('stop'),
    forceKill: () => void calls.push('force'),
  });
  await s.tick();
  const c = s.children[0]!;
  const p = s.engine.stop();
  await s.tick();
  assert.deepEqual(calls, ['stop']);
  assert.deepEqual(c.sent, []);
  await s.fire(10_000);
  assert.deepEqual(calls, ['stop', 'force']);
  assert.equal(c.killed, 0);
  c.emit('exit', null, null);
  await p;
  assert.equal(s.engine.status().state, 'off');
});

test('a spec whose graceful stop works: the child exits and force is never used', async () => {
  const calls: string[] = [];
  const s = setup('free', true, false, { stop: () => void calls.push('stop'), forceKill: () => void calls.push('force') });
  await s.tick();
  const p = s.engine.stop();
  await s.tick();
  s.children[0]!.emit('exit', 0, null);
  await p;
  assert.deepEqual(calls, ['stop']);
});
