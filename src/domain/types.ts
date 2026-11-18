export type SessionOrigin = 'stream_online' | 'implicit' | 'manual' | 'test';
export type PaidType = 'sub' | 'resub' | 'giftsub' | 'cheer' | 'donation';
export type EventSource = 'twitch' | 'donolink';
export interface Person {
  id: string;
  login: string;
  name: string;
}
export interface SessionRow {
  id: number;
  startedAt: Date;
  endedAt: Date | null;
  origin: SessionOrigin;
  isTest: boolean;
}
/** amount: sub 1, resub = months, giftsub = number of subs given, cheer = Bits, donation = cents. */
export interface EventRow {
  sessionId: number;
  source: EventSource;
  externalId: string;
  type: PaidType;
  /** null = anonymous */
  user: Person | null;
  amount: number;
  refundedCents: number;
  currency: string | null;
  occurredAt: Date;
}
export interface ChatCountRow {
  userId: string;
  login: string;
  name: string;
  count: number;
  firstAt: Date;
  lastAt: Date;
}
