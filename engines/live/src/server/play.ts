/** Coordinates "Speel af in OBS": asks every connected overlay to play test credits and collects the answers. */
export interface OverlayLink {
  send(data: string): void;
}

export type PlayFailure = 'live' | 'noOverlay' | 'notActive' | 'busy' | 'streaming' | 'timeout';
export type PlayResult = { ok: true } | { ok: false; reason: PlayFailure };

interface Pending {
  waiting: Set<OverlayLink>;
  firstReason: PlayFailure | null;
  finish(result: PlayResult): void;
}

export class PlayCoordinator {
  private readonly links = new Set<OverlayLink>();
  private readonly pending = new Map<string, Pending>();
  private readonly timeoutMs: number;
  private readonly setTimer: typeof setTimeout;
  private readonly clearTimer: typeof clearTimeout;
  private counter = 0;

  constructor(o: { timeoutMs: number; setTimer?: typeof setTimeout; clearTimer?: typeof clearTimeout }) {
    this.timeoutMs = o.timeoutMs;
    this.setTimer = o.setTimer ?? ((...a: Parameters<typeof setTimeout>) => setTimeout(...a)) as typeof setTimeout;
    this.clearTimer = o.clearTimer ?? ((...a: Parameters<typeof clearTimeout>) => clearTimeout(...a)) as typeof clearTimeout;
  }

  get count(): number {
    return this.links.size;
  }

  add(l: OverlayLink): void {
    this.links.add(l);
  }

  remove(l: OverlayLink): void {
    this.links.delete(l);
    for (const p of [...this.pending.values()]) {
      if (p.waiting.delete(l)) this.settle(p);
    }
  }

  play(): Promise<PlayResult> {
    if (this.links.size === 0) return Promise.resolve({ ok: false, reason: 'noOverlay' });
    const id = `play-${Date.now().toString(36)}-${(this.counter += 1)}`;
    return new Promise<PlayResult>((resolve) => {
      const timer = this.setTimer(() => finish({ ok: false, reason: 'timeout' }), this.timeoutMs);
      const finish = (result: PlayResult): void => {
        if (!this.pending.delete(id)) return;
        this.clearTimer(timer);
        resolve(result);
      };
      const entry: Pending = { waiting: new Set(this.links), firstReason: null, finish };
      this.pending.set(id, entry);
      const frame = JSON.stringify({ type: 'play', id, test: true });
      for (const l of [...entry.waiting]) {
        try {
          l.send(frame);
        } catch {
          entry.waiting.delete(l);
        }
      }
      this.settle(entry);
    });
  }

  reply(l: OverlayLink, msg: unknown): void {
    if (typeof msg !== 'object' || msg === null) return;
    const m = msg as { type?: unknown; id?: unknown; ok?: unknown; reason?: unknown };
    if (m.type !== 'playResult' || typeof m.id !== 'string' || typeof m.ok !== 'boolean') return;
    const p = this.pending.get(m.id);
    if (!p || !p.waiting.delete(l)) return;
    if (m.ok) return p.finish({ ok: true });
    p.firstReason ??= m.reason === 'streaming' || m.reason === 'busy' ? m.reason : 'notActive';
    this.settle(p);
  }

  /** When nobody is left to answer, resolve with the first failure. */
  private settle(p: Pending): void {
    if (p.waiting.size === 0) p.finish({ ok: false, reason: p.firstReason ?? 'noOverlay' });
  }
}
