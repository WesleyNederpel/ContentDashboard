import type { ChatHub } from './hub.ts';
import type { ChatBadge, ChatMessage, ChatPart, ChatRemoval } from './types.ts';

type Obj = Record<string, unknown>;

export type BadgeResolver = (setId: string, id: string) => ChatBadge | null;
export type TwitchChatResult = { message: ChatMessage } | { removal: ChatRemoval } | null;

// The four chat-only subscription types; channel.chat.message is handled separately.
export const TWITCH_CHAT_TYPES: ReadonlySet<string> = new Set([
  'channel.chat.message_delete',
  'channel.chat.clear_user_messages',
  'channel.chat.clear',
  'channel.chat.notification',
]);

const PALETTE = [
  '#FF0000', '#0000FF', '#008000', '#B22222', '#FF7F50', '#9ACD32', '#FF4500', '#2E8B57',
  '#DAA520', '#D2691E', '#5F9EA0', '#1E90FF', '#FF69B4', '#8A2BE2', '#00FF7F',
];

function isObj(v: unknown): v is Obj {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}
function str(o: Obj, key: string): string | null {
  const v = o[key];
  return typeof v === 'string' && v !== '' ? v : null;
}

export function defaultColor(userId: string): string {
  let h = 0;
  for (let i = 0; i < userId.length; i++) h = (h * 31 + userId.charCodeAt(i)) >>> 0;
  return PALETTE[h % PALETTE.length]!;
}

export function emoteUrl(id: string, formats: unknown): string {
  const animated = Array.isArray(formats) && formats.includes('animated');
  return `https://static-cdn.jtvnw.net/emoticons/v2/${id}/${animated ? 'animated' : 'static'}/dark/3.0`;
}

function displayName(e: Obj): string | null {
  const name = str(e, 'chatter_user_name');
  const login = str(e, 'chatter_user_login');
  if (!name || !login) return null;
  return name.toLowerCase() !== login ? `${name} (${login})` : name;
}

function colorOf(e: Obj, userId: string): string {
  const c = e.color;
  return typeof c === 'string' && /^#[0-9a-fA-F]{6}$/.test(c) ? c : defaultColor(userId);
}

function badgesOf(e: Obj, resolve: BadgeResolver): { badges: ChatBadge[]; mod: boolean } {
  const raw = Array.isArray(e.badges) ? e.badges : [];
  const badges: ChatBadge[] = [];
  let mod = false;
  for (const b of raw) {
    if (!isObj(b)) continue;
    const setId = str(b, 'set_id');
    if (!setId || typeof b.id !== 'string') continue;
    if (setId === 'moderator') mod = true;
    const r = resolve(setId, b.id);
    if (r) badges.push(r);
  }
  return { badges, mod };
}

function partsOf(message: unknown): ChatPart[] | null {
  if (!isObj(message) || !Array.isArray(message.fragments)) return null;
  const parts: ChatPart[] = [];
  for (const f of message.fragments) {
    if (!isObj(f)) return null;
    const text = typeof f.text === 'string' ? f.text : '';
    if (f.type === 'emote' && isObj(f.emote)) {
      const id = f.emote.id;
      if (typeof id === 'string' && /^[A-Za-z0-9_]+$/.test(id)) {
        parts.push({ kind: 'emote', url: emoteUrl(id, f.emote.format), alt: text });
        continue;
      }
    }
    parts.push({ kind: 'text', text });
  }
  return parts;
}

// /me arrives as text wrapped in \u0001ACTION ...\u0001.
function stripAction(parts: ChatPart[]): boolean {
  const first = parts[0];
  if (!first || first.kind !== 'text' || !first.text.startsWith('\u0001ACTION ')) return false;
  first.text = first.text.slice('\u0001ACTION '.length);
  const last = parts[parts.length - 1]!;
  if (last.kind === 'text' && last.text.endsWith('\u0001')) last.text = last.text.slice(0, -1);
  return true;
}

function chatMessage(e: Obj, badges: BadgeResolver): ChatMessage | null {
  const messageId = str(e, 'message_id');
  const userId = str(e, 'chatter_user_id');
  const name = displayName(e);
  const parts = partsOf(e.message);
  if (!messageId || !userId || !name || !parts) return null;
  const action = stripAction(parts);
  let reply: ChatMessage['reply'] = null;
  if (isObj(e.reply)) {
    const parent = str(e.reply, 'parent_user_name');
    const body = str(e.reply, 'parent_message_body');
    if (parent && body) reply = { name: parent, text: body };
  }
  const b = badgesOf(e, badges);
  return {
    id: `tw:${messageId}`,
    platform: 'twitch',
    userId,
    name,
    color: colorOf(e, userId),
    badges: b.badges,
    mod: b.mod,
    action,
    reply,
    parts,
    streak: null,
  };
}

// Docs: https://dev.twitch.tv/docs/eventsub/reference/chat
// notice_type 'watch_streak', count in event.watch_streak.streak_count.
function notification(e: Obj, badges: BadgeResolver): ChatMessage | null {
  if (e.notice_type !== 'watch_streak' || !isObj(e.watch_streak)) return null;
  const count = e.watch_streak.streak_count;
  if (typeof count !== 'number' || !Number.isFinite(count)) return null;
  const messageId = str(e, 'message_id');
  const userId = str(e, 'chatter_user_id');
  const name = displayName(e);
  if (!messageId || !userId || !name) return null;
  const b = badgesOf(e, badges);
  return {
    id: `tw:${messageId}`,
    platform: 'twitch',
    userId,
    name,
    color: colorOf(e, userId),
    badges: b.badges,
    mod: b.mod,
    action: false,
    reply: null,
    parts: [],
    streak: count,
  };
}

export function normalizeTwitchChat(type: string, event: unknown, badges: BadgeResolver): TwitchChatResult {
  if (!isObj(event)) return null;
  switch (type) {
    case 'channel.chat.message': {
      const message = chatMessage(event, badges);
      return message ? { message } : null;
    }
    case 'channel.chat.notification': {
      const message = notification(event, badges);
      return message ? { message } : null;
    }
    case 'channel.chat.message_delete': {
      const id = str(event, 'message_id');
      return id ? { removal: { by: 'id', id: `tw:${id}` } } : null;
    }
    case 'channel.chat.clear_user_messages': {
      const userId = str(event, 'target_user_id');
      return userId ? { removal: { by: 'user', platform: 'twitch', userId } } : null;
    }
    case 'channel.chat.clear':
      return { removal: { by: 'all', platform: 'twitch' } };
    default:
      return null;
  }
}

/** Builds the EventSub chat callback: normalizes each event and feeds the hub. */
export function twitchChatSink(
  hub: Pick<ChatHub, 'add' | 'remove'>,
  badges: BadgeResolver,
): (type: string, event: unknown) => void {
  return (type, event) => {
    const r = normalizeTwitchChat(type, event, badges);
    if (!r) return;
    if ('message' in r) hub.add(r.message);
    else hub.remove(r.removal);
  };
}
