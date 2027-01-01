import { DatabaseSync } from 'node:sqlite';
import type {
  ChatCountRow,
  EventRow,
  EventSource,
  PaidType,
  Person,
  SessionOrigin,
  SessionRow,
} from '../domain/types.ts';

export const SCHEMA_V1 = `
CREATE TABLE sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  origin TEXT NOT NULL CHECK (origin IN ('stream_online','implicit','manual','test')),
  is_test INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL REFERENCES sessions(id),
  source TEXT NOT NULL CHECK (source IN ('twitch','donolink')),
  external_id TEXT NOT NULL,
  type TEXT NOT NULL CHECK (type IN ('sub','resub','giftsub','cheer','donation')),
  user_id TEXT,
  user_login TEXT,
  user_name TEXT,
  amount INTEGER NOT NULL,
  refunded_cents INTEGER NOT NULL DEFAULT 0,
  currency TEXT,
  occurred_at TEXT NOT NULL,
  raw_json TEXT NOT NULL,
  UNIQUE (source, external_id)
);
CREATE INDEX events_session ON events(session_id);
CREATE TABLE chat_counts (
  session_id INTEGER NOT NULL REFERENCES sessions(id),
  user_id TEXT NOT NULL,
  user_login TEXT NOT NULL,
  user_name TEXT NOT NULL,
  count INTEGER NOT NULL,
  first_at TEXT NOT NULL,
  last_at TEXT NOT NULL,
  PRIMARY KEY (session_id, user_id)
);
CREATE TABLE snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL REFERENCES sessions(id),
  created_at TEXT NOT NULL,
  json TEXT NOT NULL
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL);
CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE seen_messages (
  source TEXT NOT NULL,
  external_id TEXT NOT NULL,
  seen_at TEXT NOT NULL,
  PRIMARY KEY (source, external_id)
);
`;

/** Index n migrates user_version n to n + 1. */
const MIGRATIONS: string[] = [
  SCHEMA_V1,
  'ALTER TABLE events ADD COLUMN gifted INTEGER NOT NULL DEFAULT 0;',
  // Donations made while the app was off: they count for the goal but belong to no session (so not to any credits).
  `CREATE TABLE offline_donations (
     id INTEGER PRIMARY KEY AUTOINCREMENT,
     external_id TEXT NOT NULL UNIQUE,
     user_name TEXT,
     amount INTEGER NOT NULL,
     refunded_cents INTEGER NOT NULL DEFAULT 0,
     occurred_at TEXT NOT NULL
   );`,
];

type Row = Record<string, unknown>;

function toSession(r: Row): SessionRow {
  return {
    id: r.id as number,
    startedAt: new Date(r.started_at as string),
    endedAt: r.ended_at === null ? null : new Date(r.ended_at as string),
    origin: r.origin as SessionOrigin,
    isTest: r.is_test === 1,
  };
}

export interface DonationMark {
  afterEventId: number;
  afterOfflineId: number;
}

export class Store {
  readonly #db: DatabaseSync;

  private constructor(db: DatabaseSync) {
    this.#db = db;
  }

  static open(path: string): Store {
    const db = new DatabaseSync(path);
    db.exec('PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;');
    const row = db.prepare('PRAGMA user_version').get() as { user_version: number };
    for (let v = row.user_version; v < MIGRATIONS.length; v++) {
      db.exec('BEGIN');
      try {
        db.exec(MIGRATIONS[v]!);
        db.exec('PRAGMA user_version = ' + String(v + 1));
        db.exec('COMMIT');
      } catch (err) {
        db.exec('ROLLBACK');
        throw err;
      }
    }
    return new Store(db);
  }

  close(): void {
    this.#db.close();
  }

  /** Runs `fn` in one transaction: COMMIT when it returns, ROLLBACK (and rethrow) when it throws. Not re-entrant. */
  transaction<T>(fn: () => T): T {
    this.#db.exec('BEGIN');
    try {
      const result = fn();
      this.#db.exec('COMMIT');
      return result;
    } catch (err) {
      this.#db.exec('ROLLBACK');
      throw err;
    }
  }

  openSession(origin: SessionOrigin, startedAt: Date, isTest = false): number {
    const r = this.#db
      .prepare('INSERT INTO sessions (started_at, origin, is_test) VALUES (?, ?, ?)')
      .run(startedAt.toISOString(), origin, isTest ? 1 : 0);
    return Number(r.lastInsertRowid);
  }

  closeSession(id: number, endedAt: Date): void {
    this.#db.prepare('UPDATE sessions SET ended_at = ? WHERE id = ?').run(endedAt.toISOString(), id);
  }

  reopenSession(id: number): void {
    this.#db.prepare('UPDATE sessions SET ended_at = NULL WHERE id = ?').run(id);
  }

  updateSession(id: number, patch: { startedAt?: Date; origin?: SessionOrigin }): void {
    if (patch.startedAt) {
      this.#db.prepare('UPDATE sessions SET started_at = ? WHERE id = ?').run(patch.startedAt.toISOString(), id);
    }
    if (patch.origin) {
      this.#db.prepare('UPDATE sessions SET origin = ? WHERE id = ?').run(patch.origin, id);
    }
  }

  getOpenSession(): SessionRow | null {
    const r = this.#db
      .prepare('SELECT * FROM sessions WHERE ended_at IS NULL AND is_test = 0 ORDER BY id DESC LIMIT 1')
      .get();
    return r ? toSession(r) : null;
  }

  getLastClosedSession(excludeOrigin?: SessionOrigin): SessionRow | null {
    const r = this.#db
      .prepare(
        `SELECT * FROM sessions WHERE ended_at IS NOT NULL AND is_test = 0 AND (? IS NULL OR origin != ?)
         ORDER BY ended_at DESC, id DESC LIMIT 1`,
      )
      .get(excludeOrigin ?? null, excludeOrigin ?? null);
    return r ? toSession(r) : null;
  }

  getSession(id: number): SessionRow | null {
    const r = this.#db.prepare('SELECT * FROM sessions WHERE id = ?').get(id);
    return r ? toSession(r) : null;
  }

  listSessions(limit: number): SessionRow[] {
    return this.#db
      .prepare('SELECT * FROM sessions WHERE is_test = 0 ORDER BY started_at DESC, id DESC LIMIT ?')
      .all(limit)
      .map(toSession);
  }

  getLatestTestSession(): SessionRow | null {
    const r = this.#db.prepare('SELECT * FROM sessions WHERE is_test = 1 ORDER BY id DESC LIMIT 1').get();
    return r ? toSession(r) : null;
  }

  lastActivityAt(sessionId: number): Date | null {
    const r = this.#db
      .prepare(
        `SELECT MAX(t) AS t FROM (
           SELECT MAX(occurred_at) AS t FROM events WHERE session_id = ?
           UNION ALL
           SELECT MAX(last_at) AS t FROM chat_counts WHERE session_id = ?
         )`,
      )
      .get(sessionId, sessionId) as { t: string | null };
    return r.t ? new Date(r.t) : null;
  }

  /** Returns false when this message was already seen. */
  markSeen(source: EventSource, externalId: string, at: Date): boolean {
    const r = this.#db
      .prepare('INSERT OR IGNORE INTO seen_messages (source, external_id, seen_at) VALUES (?, ?, ?)')
      .run(source, externalId, at.toISOString());
    return Number(r.changes) > 0;
  }

  /** Returns false when an event with this source+externalId already exists. */
  insertEvent(
    e: Omit<EventRow, 'refundedCents' | 'gifted'> & { refundedCents?: number; gifted?: boolean; raw: unknown },
  ): boolean {
    const r = this.#db
      .prepare(
        `INSERT OR IGNORE INTO events
           (session_id, source, external_id, type, user_id, user_login, user_name,
            amount, refunded_cents, currency, occurred_at, raw_json, gifted)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      )
      .run(
        e.sessionId,
        e.source,
        e.externalId,
        e.type,
        e.user?.id ?? null,
        e.user?.login ?? null,
        e.user?.name ?? null,
        e.amount,
        e.refundedCents ?? 0,
        e.currency,
        e.occurredAt.toISOString(),
        JSON.stringify(e.raw),
        e.gifted ? 1 : 0,
      );
    return Number(r.changes) > 0;
  }

  /** Sets the refunded amount of a stored event or offline donation; true only when a row actually changed. */
  updateRefund(source: EventSource, externalId: string, refundedCents: number): boolean {
    const event = this.#db
      .prepare('UPDATE events SET refunded_cents = ? WHERE source = ? AND external_id = ? AND refunded_cents <> ?')
      .run(refundedCents, source, externalId, refundedCents);
    if (Number(event.changes) > 0) return true;
    if (source !== 'donolink') return false;
    const offline = this.#db
      .prepare('UPDATE offline_donations SET refunded_cents = ? WHERE external_id = ? AND refunded_cents <> ?')
      .run(refundedCents, externalId, refundedCents);
    return Number(offline.changes) > 0;
  }

  incrementChat(sessionId: number, user: Person, at: Date): void {
    const iso = at.toISOString();
    this.#db
      .prepare(
        `INSERT INTO chat_counts (session_id, user_id, user_login, user_name, count, first_at, last_at)
         VALUES (?, ?, ?, ?, 1, ?, ?)
         ON CONFLICT (session_id, user_id) DO UPDATE SET
           count = count + 1,
           user_login = excluded.user_login,
           user_name = excluded.user_name,
           first_at = MIN(first_at, excluded.first_at),
           last_at = MAX(last_at, excluded.last_at)`,
      )
      .run(sessionId, user.id, user.login, user.name, iso, iso);
  }

  chatCounts(sessionId: number): ChatCountRow[] {
    return this.#db
      .prepare('SELECT * FROM chat_counts WHERE session_id = ? ORDER BY count DESC, first_at, user_id')
      .all(sessionId)
      .map((r) => ({
        userId: r.user_id as string,
        login: r.user_login as string,
        name: r.user_name as string,
        count: r.count as number,
        firstAt: new Date(r.first_at as string),
        lastAt: new Date(r.last_at as string),
      }));
  }

  events(sessionId: number): EventRow[] {
    return this.#db
      .prepare('SELECT * FROM events WHERE session_id = ? ORDER BY occurred_at, id')
      .all(sessionId)
      .map((r) => ({
        sessionId: r.session_id as number,
        source: r.source as EventSource,
        externalId: r.external_id as string,
        type: r.type as PaidType,
        user:
          r.user_id === null
            ? null
            : { id: r.user_id as string, login: r.user_login as string, name: r.user_name as string },
        amount: r.amount as number,
        refundedCents: r.refunded_cents as number,
        gifted: r.gifted === 1,
        currency: r.currency as string | null,
        occurredAt: new Date(r.occurred_at as string),
      }));
  }

  /** Returns false when this donation is already there. */
  insertOfflineDonation(d: { externalId: string; name: string | null; cents: number; refundedCents: number; occurredAt: Date }): boolean {
    const r = this.#db
      .prepare(
        `INSERT OR IGNORE INTO offline_donations (external_id, user_name, amount, refunded_cents, occurred_at)
         VALUES (?, ?, ?, ?, ?)`,
      )
      .run(d.externalId, d.name, d.cents, d.refundedCents, d.occurredAt.toISOString());
    return Number(r.changes) > 0;
  }

  /** Newest donation that was not fully refunded, made during a real session or while the app was off. */
  latestDonation(): { name: string | null; amount: number } | null {
    const r = this.#db
      .prepare(
        `SELECT name, net FROM (
           SELECT e.user_name AS name, e.amount - e.refunded_cents AS net, e.occurred_at AS at
           FROM events e JOIN sessions s ON s.id = e.session_id
           WHERE s.is_test = 0 AND e.type = 'donation'
           UNION ALL
           SELECT user_name, amount - refunded_cents, occurred_at FROM offline_donations
         ) WHERE net > 0 ORDER BY at DESC LIMIT 1`,
      )
      .get();
    return r ? { name: r.name as string | null, amount: r.net as number } : null;
  }

  /** Newest event of one of these types over all real sessions. */
  latestEvent(types: readonly Exclude<PaidType, 'donation'>[]): { user: Person | null; amount: number } | null {
    if (types.length === 0) return null;
    const r = this.#db
      .prepare(
        `SELECT e.user_id, e.user_login, e.user_name, e.amount
         FROM events e JOIN sessions s ON s.id = e.session_id
         WHERE s.is_test = 0 AND e.type IN (${types.map(() => '?').join(',')})
         ORDER BY e.occurred_at DESC, e.id DESC LIMIT 1`,
      )
      .get(...types);
    if (!r) return null;
    return {
      user:
        r.user_id === null
          ? null
          : { id: r.user_id as string, login: r.user_login as string, name: r.user_name as string },
      amount: r.amount as number,
    };
  }

  /** Newest row ids (0 when empty). Ids only grow, so they mark "from here on". */
  donationMark(): DonationMark {
    const r = this.#db
      .prepare(
        `SELECT (SELECT COALESCE(MAX(id), 0) FROM events) AS e,
                (SELECT COALESCE(MAX(id), 0) FROM offline_donations) AS o`,
      )
      .get() as { e: number; o: number };
    return { afterEventId: r.e, afterOfflineId: r.o };
  }

  /** Donated cents, refunds taken off, stored after the mark: in real sessions and while the app was off. */
  donatedAfter(mark: DonationMark): number {
    const r = this.#db
      .prepare(
        `SELECT (SELECT COALESCE(SUM(e.amount - e.refunded_cents), 0)
                 FROM events e JOIN sessions s ON s.id = e.session_id
                 WHERE s.is_test = 0 AND e.type = 'donation' AND e.id > ?)
              + (SELECT COALESCE(SUM(amount - refunded_cents), 0) FROM offline_donations WHERE id > ?) AS total`,
      )
      .get(mark.afterEventId, mark.afterOfflineId) as { total: number };
    return r.total;
  }

  saveSnapshot(sessionId: number, json: string, at: Date): number {
    const r = this.#db
      .prepare('INSERT INTO snapshots (session_id, created_at, json) VALUES (?, ?, ?)')
      .run(sessionId, at.toISOString(), json);
    return Number(r.lastInsertRowid);
  }

  snapshots(sessionId: number): Array<{ id: number; createdAt: Date }> {
    return this.#db
      .prepare('SELECT id, created_at FROM snapshots WHERE session_id = ? ORDER BY created_at DESC, id DESC')
      .all(sessionId)
      .map((r) => ({ id: r.id as number, createdAt: new Date(r.created_at as string) }));
  }

  getSnapshot(id: number): { id: number; sessionId: number; createdAt: Date; json: string } | null {
    const r = this.#db.prepare('SELECT * FROM snapshots WHERE id = ?').get(id);
    return r
      ? {
          id: r.id as number,
          sessionId: r.session_id as number,
          createdAt: new Date(r.created_at as string),
          json: r.json as string,
        }
      : null;
  }

  getSetting<T>(key: string): T | undefined {
    const r = this.#db.prepare('SELECT value_json FROM settings WHERE key = ?').get(key);
    return r ? (JSON.parse(r.value_json as string) as T) : undefined;
  }

  putSetting(key: string, value: unknown): void {
    this.#db
      .prepare(
        'INSERT INTO settings (key, value_json) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value_json = excluded.value_json',
      )
      .run(key, JSON.stringify(value));
  }

  getState(key: string): string | undefined {
    const r = this.#db.prepare('SELECT value FROM state WHERE key = ?').get(key);
    return r ? (r.value as string) : undefined;
  }

  setState(key: string, value: string): void {
    this.#db
      .prepare('INSERT INTO state (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value')
      .run(key, value);
  }
}
