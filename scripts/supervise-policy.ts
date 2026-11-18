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

export interface ChildLike {
  kill(signal?: NodeJS.Signals): boolean;
  once(event: 'exit', cb: (code: number | null, signal: NodeJS.Signals | null) => void): unknown;
  once(event: 'error', cb: (err: Error) => void): unknown;
}

export interface SuperviseLog {
  info(msg: string, meta?: Record<string, unknown>): void;
  error(msg: string, meta?: Record<string, unknown>): void;
}

export interface SupervisorDeps {
  spawn: () => ChildLike;
  now: () => number;
  setTimer: (fn: () => void, ms: number) => unknown;
  clearTimer: (handle: unknown) => void;
  log: SuperviseLog;
  onStopped: () => void;
}

export interface Supervisor {
  start(): void;
  /** Forward the signal to the child and never restart again. */
  stop(signal: NodeJS.Signals): void;
}

export function createSupervisor(deps: SupervisorDeps): Supervisor {
  const policy = new RestartPolicy();
  let child: ChildLike | null = null;
  let timer: unknown = null;
  let stopping = false;
  let startedAt = 0;

  function launch(): void {
    timer = null;
    startedAt = deps.now();
    let handled = false;
    const c = deps.spawn();
    child = c;
    const finish = (info: Record<string, unknown>): void => {
      if (handled) return;
      handled = true;
      child = null;
      if (stopping) {
        deps.onStopped();
        return;
      }
      const delay = policy.onExit(deps.now() - startedAt);
      deps.log.error('app exited, restarting', { ...info, restartInMs: delay });
      timer = deps.setTimer(launch, delay);
    };
    c.once('exit', (code, signal) => finish({ code, signal }));
    c.once('error', (err) => finish({ error: err.message }));
  }

  return {
    start(): void {
      deps.log.info('supervisor started');
      launch();
    },
    stop(signal: NodeJS.Signals): void {
      stopping = true;
      if (timer !== null) {
        deps.clearTimer(timer);
        timer = null;
      }
      if (child) child.kill(signal);
      else deps.onStopped();
    },
  };
}
