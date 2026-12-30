import type { Store } from '../db/store.ts';
import { buildStreamData, type StreamDataFrame } from '../domain/stream-data.ts';
import type { Logger } from '../log.ts';

const SUB_TOTAL_KEY = 'stream.subTotal';
/** The database is local, so subs, Bits and donations show up almost at once. */
const DB_MS = 2000;
const TWITCH_MS = 30_000;

interface Deps {
  store: Store;
  log: Logger;
  latestFollower: () => Promise<string | null>;
  subTotal: () => Promise<number | null>;
  dbMs?: number;
  twitchMs?: number;
}

/** Sends the /stream overlays their numbers: once on connect, then only when something changed. */
export class StreamDataHub {
  readonly #deps: Deps;
  readonly #listeners = new Set<(f: StreamDataFrame) => void>();
  #follower: string | null = null;
  #subTotal: number | null;
  #last = '';
  #dbTimer: ReturnType<typeof setInterval> | null = null;
  #twitchTimer: ReturnType<typeof setInterval> | null = null;
  #polling = false;
  #stopped = false;

  constructor(deps: Deps) {
    this.#deps = deps;
    // The last known count bridges a restart or a Twitch hiccup.
    const saved = Number(deps.store.getState(SUB_TOTAL_KEY) ?? Number.NaN);
    this.#subTotal = Number.isInteger(saved) ? saved : null;
  }

  get subTotal(): number | null {
    return this.#subTotal;
  }

  /** Nothing is polled while no overlay is open. */
  subscribe(fn: (f: StreamDataFrame) => void): () => void {
    this.#listeners.add(fn);
    if (this.#dbTimer === null) {
      this.#dbTimer = setInterval(() => this.push(), this.#deps.dbMs ?? DB_MS);
      this.#twitchTimer = setInterval(() => void this.pollTwitch(), this.#deps.twitchMs ?? TWITCH_MS);
      void this.pollTwitch();
    }
    const frame = this.#build();
    if (frame) {
      if (this.#listeners.size === 1) this.#last = JSON.stringify(frame);
      fn(frame);
    }
    return () => {
      this.#listeners.delete(fn);
      if (this.#listeners.size === 0) this.#clear();
    };
  }

  /** Rebuilds the numbers and sends them when they differ from the last ones sent. */
  push(): void {
    if (this.#listeners.size === 0) return;
    const frame = this.#build();
    if (!frame) return;
    const json = JSON.stringify(frame);
    if (json === this.#last) return;
    this.#last = json;
    for (const fn of this.#listeners) fn(frame);
  }

  async pollTwitch(): Promise<void> {
    if (this.#polling) return;
    this.#polling = true;
    try {
      const [follower, total] = await Promise.all([this.#deps.latestFollower(), this.#deps.subTotal()]);
      if (this.#stopped) return; // the store may be closed by now
      if (follower !== null) this.#follower = follower;
      if (total !== null && total !== this.#subTotal) {
        this.#subTotal = total;
        this.#deps.store.setState(SUB_TOTAL_KEY, String(total));
      }
      this.push();
    } catch (e) {
      this.#deps.log.warn('stream data: poll failed', { error: e instanceof Error ? e.name : 'unknown' });
    } finally {
      this.#polling = false;
    }
  }

  stop(): void {
    this.#stopped = true;
    this.#clear();
    this.#listeners.clear();
  }

  #build(): StreamDataFrame | null {
    try {
      return buildStreamData(this.#deps.store, this.#follower, this.#subTotal);
    } catch (e) {
      // A database hiccup must not take the app (and the chat) down.
      this.#deps.log.warn('stream data: build failed', { error: e instanceof Error ? e.name : 'unknown' });
      return null;
    }
  }

  #clear(): void {
    if (this.#dbTimer !== null) clearInterval(this.#dbTimer);
    if (this.#twitchTimer !== null) clearInterval(this.#twitchTimer);
    this.#dbTimer = null;
    this.#twitchTimer = null;
  }
}
