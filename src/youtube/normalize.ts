import { YOUTUBE_ROLE_COLORS } from '../chat/colors.ts';
import type { ChatBadge, ChatMessage, ChatRemoval } from '../chat/types.ts';

type Obj = Record<string, unknown>;
export type YouTubeChatResult = { message: ChatMessage } | { removal: ChatRemoval } | null;

function isObj(v: unknown): v is Obj {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}
function str(o: Obj, key: string): string | null {
  const v = o[key];
  return typeof v === 'string' && v !== '' ? v : null;
}

// Docs: https://developers.google.com/youtube/v3/live/docs/liveChatMessages
function textMessage(id: string, snippet: Obj, author: unknown): ChatMessage | null {
  if (!isObj(author)) return null;
  const userId = str(author, 'channelId');
  const name = str(author, 'displayName');
  const text = str(snippet, 'displayMessage'); // non-string and '' both give null
  if (!userId || !name || text === null) return null;
  const owner = author.isChatOwner === true;
  const moderator = author.isChatModerator === true;
  const member = author.isChatSponsor === true;
  const verified = author.isVerified === true;
  const badges: ChatBadge[] = [];
  if (owner) badges.push({ url: '/chat/icons/yt-owner.svg', title: 'Kanaaleigenaar' });
  if (moderator) badges.push({ url: '/chat/icons/yt-moderator.svg', title: 'Moderator' });
  if (member) badges.push({ url: '/chat/icons/yt-member.svg', title: 'Lid' });
  if (verified) badges.push({ url: '/chat/icons/yt-verified.svg', title: 'Geverifieerd' });
  const color = owner
    ? YOUTUBE_ROLE_COLORS.owner
    : moderator
      ? YOUTUBE_ROLE_COLORS.moderator
      : member
        ? YOUTUBE_ROLE_COLORS.member
        : YOUTUBE_ROLE_COLORS.default;
  return {
    id: `yt:${id}`,
    platform: 'youtube',
    userId,
    name,
    color,
    badges,
    mod: moderator,
    action: false,
    reply: null,
    parts: [{ kind: 'text', text }],
    streak: null,
  };
}

export function normalizeYouTubeItem(item: unknown): YouTubeChatResult {
  if (!isObj(item)) return null;
  const id = str(item, 'id');
  const snippet = item.snippet;
  if (!id || !isObj(snippet)) return null;
  switch (snippet.type) {
    case 'textMessageEvent': {
      const message = textMessage(id, snippet, item.authorDetails);
      return message ? { message } : null;
    }
    case 'messageDeletedEvent': {
      const d = snippet.messageDeletedDetails;
      const deleted = isObj(d) ? str(d, 'deletedMessageId') : null;
      return deleted ? { removal: { by: 'id', id: `yt:${deleted}` } } : null;
    }
    case 'userBannedEvent': {
      const d = snippet.userBannedDetails;
      const u = isObj(d) ? d.bannedUserDetails : null;
      const userId = isObj(u) ? str(u, 'channelId') : null;
      return userId ? { removal: { by: 'user', platform: 'youtube', userId } } : null;
    }
    default:
      return null;
  }
}
