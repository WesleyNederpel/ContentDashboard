// Copied unchanged from stream-end-credits/scripts/supervise-policy.ts on 2026-11-30.
// Moves into the engines folder in Task 5; keep in sync until then.
// Restart policy and supervisor core. Spawn, timers and clock are injected so tests never start real processes.

export const BASE_DELAY_MS = 5_000;
export const MAX_DELAY_MS = 60_000;
export const STABLE_UPTIME_MS = 10 * 60_000;

export class RestartPolicy {
  private next = BASE_DELAY_MS;

  /** Returns the delay before the next restart, given how long the child ran. */
  onExit(uptimeMs: number): number {
    if (uptimeMs >= STABLE_UPTIME_MS) this.next = BASE_DELAY_MS;
    const delay = this.next;
    this.next = Math.min(this.next * 2, MAX_DELAY_MS);
    return delay;
  }
}

export const STOP_GRACE_MS = 5_000;

export interface ChildLike {
  pid?: number | undefined;
  kill(signal?: NodeJS.Signals): boolean;
  send?(message: unknown): boolean;
  once(event: 'exit', cb: (code: number | null, signal: NodeJS.Signals | null) => void): unknown;
  on(event: 'error', cb: (err: Error) => void): unknown;
}

export interface SuperviseLog {
  info(msg: string, meta?: Record<string, unknown>): void;
  warn(msg: string, meta?: Record<string, unknown>): void;
  error(msg: string, meta?: Record<string, unknown>): void;
}

export interface SupervisorDeps {
  spawn: () => ChildLike;
  /** Resolves true when an app already answers on its port (1 s timeout inside the real probe). */
  probe: () => Promise<boolean>;
  now: () => number;
  setTimer: (fn: () => void, ms: number) => unknown;
  clearTimer: (handle: unknown) => void;
  log: SuperviseLog;
  onStopped: () => void;
}

export interface Supervisor {
  start(): void;
  /** Ask the child to shut down gracefully (hard kill after a grace period) and never restart again. */
  stop(): void;
}

export function createSupervisor(deps: SupervisorDeps): Supervisor {
  const policy = new RestartPolicy();
  let child: ChildLike | null = null;
  let timer: unknown = null;
  let killTimer: unknown = null;
  let stopping = false;
  let probing = false;
  let warnedExternal = false;
  let startedAt = 0;
  let stopped = false;

  function done(): void {
    if (stopped) return;
    stopped = true;
    if (killTimer !== null) deps.clearTimer(killTimer);
    killTimer = null;
    deps.onStopped();
  }

  function attempt(): void {
    timer = null;
    probing = true;
    void deps.probe().then(
      (busy) => afterProbe(busy),
      () => afterProbe(false),
    );
  }

  function afterProbe(busy: boolean): void {
    probing = false;
    if (stopping) return done();
    if (busy) {
      if (!warnedExternal) {
        warnedExternal = true;
        deps.log.warn('app draait al buiten de supervisor; wachten tot de poort vrij is');
      }
      timer = deps.setTimer(attempt, policy.onExit(0));
      return;
    }
    warnedExternal = false;
    launch();
  }

  function launch(): void {
    startedAt = deps.now();
    let handled = false;
    const c = deps.spawn();
    child = c;
    const finish = (info: Record<string, unknown>): void => {
      if (handled) return;
      handled = true;
      child = null;
      if (stopping) return done();
      const delay = policy.onExit(deps.now() - startedAt);
      deps.log.error('app exited, restarting', { ...info, restartInMs: delay });
      timer = deps.setTimer(attempt, delay);
    };
    c.once('exit', (code, signal) => finish({ code, signal }));
    c.on('error', (err) => {
      // An error with a pid is a failed kill/send: the child may still run, so keep waiting for its exit.
      if (c.pid !== undefined) {
        deps.log.error('app child error', { error: err.message });
        return;
      }
      finish({ error: err.message });
    });
  }

  return {
    start(): void {
      deps.log.info('supervisor started');
      attempt();
    },
    stop(): void {
      if (stopping) return;
      stopping = true;
      if (timer !== null) {
        deps.clearTimer(timer);
        timer = null;
      }
      if (child) {
        const c = child;
        let sent = false;
        try {
          sent = c.send?.({ type: 'shutdown' }) ?? false;
        } catch {
          sent = false;
        }
        if (!sent) c.kill();
        killTimer = deps.setTimer(() => {
          killTimer = null;
          c.kill();
        }, STOP_GRACE_MS);
      } else if (!probing) {
        done();
      }
    },
  };
}
