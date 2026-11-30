import type { ChildProcess } from 'node:child_process';
import { STABLE_UPTIME_MS, createSupervisor, type ChildLike, type SuperviseLog } from './supervise-policy.ts';
import type { PortOwner } from './ports.ts';

export type EngineName = 'live' | 'clip';
export type EngineState = 'off' | 'starting' | 'running' | 'crashed' | 'port_in_use' | 'missing_runtime';

export interface EngineSpec {
  name: EngineName;
  port: number;
  statusUrl: string;
  spawn(): ChildProcess;
  /** Graceful stop. Default: an IPC `{type:'stop'}` message (the live engine). The clip engine closes its stdin. */
  stop?(child: ChildProcess): void;
  /** Force stop after STOP_FORCE_MS. Default: child.kill(). The clip engine kills just its pid (taskkill), never its detached workers. */
  forceKill?(child: ChildProcess): void;
  /** The status reason when the port already has an engine of ours. Default: the old live autostart. */
  takenByUs?: string;
  /** The last line the engine printed (<= 200 chars), shown with a crash reason so a startup failure is readable. */
  lastOutput?(): string | undefined;
}

export interface EngineStatus {
  name: EngineName;
  state: EngineState;
  reason?: string;
}

export interface EngineDeps {
  /** Who is on the engine's port (see ports.ts; bound to spec.port and spec.statusUrl by the caller). */
  portOwner: () => Promise<PortOwner>;
  now: () => number;
  setTimer: (fn: () => void, ms: number) => unknown;
  clearTimer: (handle: unknown) => void;
  log: SuperviseLog;
  /** Called on every status change (main forwards it to the UI as `engines:status`). */
  onChange: (status: EngineStatus) => void;
}

export interface EngineHandle {
  status(): EngineStatus;
  stop(): Promise<void>;
}

/** Consecutive fast exits (child ran under the policy's stable uptime) before the engine counts as crashed. */
export const MAX_FAST_EXITS = 5;
/** Graceful stop, then force-kill. The copied policy has its own 5 s; the shell uses the plan's 10 s. */
export const STOP_FORCE_MS = 10_000;
const READY_POLL_MS = 1_000;
const INITIAL_RETRY_MS = 5_000;

export function startEngine(spec: EngineSpec, deps: EngineDeps): EngineHandle {
  let status: EngineStatus = { name: spec.name, state: 'off' };
  let giveUp = false;
  let stopping = false;
  let fastExits = 0;
  let startedAt = 0;
  let cur: ChildProcess | null = null;
  let readyTimer: unknown = null;
  let retryTimer: unknown = null;
  let started = false;
  let stopResolve: (() => void) | null = null;
  let stopPromise: Promise<void> | null = null;
  let stoppedDone = false;

  const set = (state: EngineState, reason?: string): void => {
    if (status.state === state && status.reason === reason) return;
    status = reason === undefined ? { name: spec.name, state } : { name: spec.name, state, reason };
    deps.onChange(status);
  };

  const clearReady = (): void => {
    if (readyTimer !== null) deps.clearTimer(readyTimer);
    readyTimer = null;
  };

  const pollReady = (): void => {
    readyTimer = deps.setTimer(() => {
      readyTimer = null;
      void deps.portOwner().then(
        (o) => {
          if (cur && status.state === 'starting' && !stopping) {
            if (o === 'ours') set('running');
            else pollReady();
          }
        },
        () => {
          // A failed check means "not ready yet": try again.
          if (cur && status.state === 'starting' && !stopping) pollReady();
        },
      );
    }, READY_POLL_MS);
  };

  const finishStop = (): void => {
    if (!stoppedDone) {
      stoppedDone = true;
      if (status.state !== 'port_in_use' && status.state !== 'missing_runtime' && status.state !== 'crashed') set('off');
    }
    // Also resolves a stop() that comes after the supervisor already ended (crashed, missing runtime).
    stopResolve?.();
  };

  const reportTaken = (owner: PortOwner): void =>
    set('port_in_use', owner === 'ours' ? (spec.takenByUs ?? 'old autostart still running') : `port ${spec.port} is used by another program`);

  const supervisor = createSupervisor({
    spawn: (): ChildLike => {
      let child: ChildProcess;
      try {
        child = spec.spawn();
      } catch (err) {
        giveUp = true;
        set('missing_runtime', (err as Error).message);
        // A stub that exits at once, so the supervisor's bookkeeping completes; giveUp stops the retry.
        const stub = {
          kill: () => true,
          once: (_e: 'exit', cb: (code: number | null, signal: NodeJS.Signals | null) => void) => void queueMicrotask(() => cb(null, null)),
          on: () => stub,
        };
        return stub as unknown as ChildLike;
      }
      cur = child;
      startedAt = deps.now();
      set('starting');
      pollReady();
      child.on('error', (err: NodeJS.ErrnoException) => {
        if (err.code === 'ENOENT') {
          giveUp = true;
          clearReady();
          set('missing_runtime', err.message);
        }
      });
      child.once('exit', (code, signal) => {
        if (cur === child) cur = null;
        clearReady();
        if (stopping) {
          // Resolve now; the supervisor then clears its pending restart timer.
          queueMicrotask(() => {
            supervisor.stop();
            finishStop();
          });
          return;
        }
        if (giveUp) return;
        fastExits = deps.now() - startedAt >= STABLE_UPTIME_MS ? 0 : fastExits + 1;
        if (fastExits >= MAX_FAST_EXITS) {
          giveUp = true;
          let last: string | undefined;
          try {
            last = spec.lastOutput?.()?.slice(0, 200);
          } catch {
            // No log to read: the plain reason is enough.
          }
          set('crashed', `exited ${fastExits} times in a row (code ${code ?? signal})${last ? `: ${last}` : ''}`);
        } else {
          set('starting', `restarting after exit (code ${code ?? signal})`);
        }
      });
      return child as unknown as ChildLike;
    },
    probe: async () => {
      if (giveUp || stopping) {
        // Ends the supervisor without another spawn (it stops after this probe).
        supervisor.stop();
        return false;
      }
      let owner: PortOwner;
      try {
        owner = await deps.portOwner();
      } catch (err) {
        set('starting', `port check failed: ${(err as Error).message}`);
        return true; // retry with the supervisor's back-off
      }
      if (owner === 'free') return false;
      reportTaken(owner);
      return true;
    },
    now: deps.now,
    setTimer: deps.setTimer,
    clearTimer: deps.clearTimer,
    log: {
      ...deps.log,
      // A requested stop ends the child on purpose: don't log it as a crash ("app exited, restarting").
      error: (msg, data) => {
        if (!stopping) deps.log.error(msg, data);
      },
    },
    onStopped: finishStop,
  });

  const initialCheck = (): void => {
    void deps.portOwner().then(
      (owner) => {
        if (stopping) return;
        if (owner === 'free') {
          started = true;
          return supervisor.start();
        }
        reportTaken(owner);
      },
      (err: Error) => {
        if (stopping) return;
        set('starting', `port check failed: ${err.message}`);
        retryTimer = deps.setTimer(() => {
          retryTimer = null;
          initialCheck();
        }, INITIAL_RETRY_MS);
      },
    );
  };
  initialCheck();

  return {
    status: () => status,
    stop(): Promise<void> {
      if (stopPromise) return stopPromise;
      stopPromise = new Promise<void>((resolve) => {
        stopResolve = resolve;
      });
      stopping = true;
      clearReady();
      if (retryTimer !== null) deps.clearTimer(retryTimer);
      retryTimer = null;
      const c = cur;
      if (!c) {
        // Nothing running: never started, already ended, or waiting for a restart.
        if (!started || stoppedDone) finishStop();
        else {
          // port_in_use during the restart loop is transient: once stopped, the engine is off.
          if (status.state === 'port_in_use') set('off');
          supervisor.stop(); // clears the restart timer, then calls finishStop
        }
        return stopPromise;
      }
      try {
        if (spec.stop) spec.stop(c);
        else c.send?.({ type: 'stop' });
      } catch {
        // No IPC channel / closed pipe: the force-kill below handles it.
      }
      const kill = deps.setTimer(() => {
        try {
          if (spec.forceKill) spec.forceKill(c);
          else c.kill();
        } catch {
          // Already gone.
        }
      }, STOP_FORCE_MS);
      void stopPromise.then(() => deps.clearTimer(kill));
      return stopPromise;
    },
  };
}

/** Longest wait for engines to stop on quit or before an update installs. */
export const STOP_ALL_MS = 15_000;

/** Stops every engine; gives up waiting after timeoutMs (a stuck engine must not block quitting). Never rejects. */
export async function stopAll(
  engines: readonly EngineHandle[],
  timeoutMs: number,
  setTimer: (fn: () => void, ms: number) => unknown,
): Promise<void> {
  const stopped = Promise.allSettled(engines.map((e) => e.stop()));
  const timeout = new Promise<void>((resolve) => void setTimer(resolve, timeoutMs));
  await Promise.race([stopped, timeout]);
}
