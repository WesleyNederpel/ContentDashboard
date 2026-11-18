import type { EventMeta, NormalizedEvent, Person } from '../domain/types.ts';

type Obj = Record<string, unknown>;

function isObj(v: unknown): v is Obj {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}
function str(o: Obj, key: string): string | null {
  const v = o[key];
  return typeof v === 'string' && v !== '' ? v : null;
}
function num(o: Obj, key: string): number | null {
  const v = o[key];
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}
function bool(o: Obj, key: string): boolean | null {
  const v = o[key];
  return typeof v === 'boolean' ? v : null;
}
function date(v: unknown): Date | null {
  if (typeof v !== 'string') return null;
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? null : d;
}
function person(o: Obj, prefix: string): Person | null {
  const id = str(o, `${prefix}_id`);
  const login = str(o, `${prefix}_login`);
  const name = str(o, `${prefix}_name`);
  return id && login && name ? { id, login, name } : null;
}
function withoutMessage(o: Obj): Obj {
  const { message: _message, ...rest } = o;
  return rest;
}

type Paid = Extract<NormalizedEvent, { kind: 'paid' }>;

function paid(
  type: Paid['type'],
  meta: EventMeta,
  user: Person | null,
  amount: number,
  event: Obj,
  gifted = false,
): NormalizedEvent {
  return {
    kind: 'paid',
    type,
    externalId: meta.messageId,
    user,
    amount,
    ...(gifted ? { gifted: true } : {}),
    at: meta.timestamp,
    raw: withoutMessage(event),
  };
}

function normalizeInner(
  subscriptionType: string,
  event: unknown,
  meta: EventMeta,
  broadcasterId: string,
): NormalizedEvent | null {
  if (!isObj(event)) return null;
  if (Number.isNaN(meta.timestamp.getTime())) return null;

  switch (subscriptionType) {
    case 'channel.chat.message': {
      const source = event['source_broadcaster_user_id'];
      if (source !== undefined && source !== null && source !== broadcasterId) return null;
      const externalId = str(event, 'message_id');
      const user = person(event, 'chatter_user');
      if (!externalId || !user) return null;
      return { kind: 'chat', externalId, user, at: meta.timestamp };
    }
    case 'channel.subscribe': {
      const isGift = bool(event, 'is_gift');
      const user = person(event, 'user');
      if (isGift === null || !user) return null;
      return paid('sub', meta, user, 1, event, isGift);
    }
    case 'channel.subscription.message': {
      const user = person(event, 'user');
      const months = num(event, 'cumulative_months');
      if (!user || months === null) return null;
      return paid('resub', meta, user, months, event);
    }
    case 'channel.subscription.gift': {
      const anonymous = bool(event, 'is_anonymous');
      const total = num(event, 'total');
      if (anonymous === null || total === null) return null;
      const user = anonymous ? null : person(event, 'user');
      if (!anonymous && !user) return null;
      return paid('giftsub', meta, user, total, event);
    }
    case 'channel.cheer': {
      const anonymous = bool(event, 'is_anonymous');
      const bits = num(event, 'bits');
      if (anonymous === null || bits === null) return null;
      const user = anonymous ? null : person(event, 'user');
      if (!anonymous && !user) return null;
      return paid('cheer', meta, user, bits, event);
    }
    case 'stream.online': {
      const startedAt = date(event['started_at']);
      return startedAt ? { kind: 'streamOnline', startedAt } : null;
    }
    case 'stream.offline':
      return { kind: 'streamOffline', endedAt: meta.timestamp };
    default:
      return null;
  }
}

/** Maps an EventSub notification event to a domain event; null = ignore. Never throws. */
export function normalize(
  subscriptionType: string,
  event: unknown,
  meta: EventMeta,
  broadcasterId: string,
): NormalizedEvent | null {
  try {
    return normalizeInner(subscriptionType, event, meta, broadcasterId);
  } catch {
    return null;
  }
}
