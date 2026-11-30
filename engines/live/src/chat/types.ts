export type Platform = 'twitch' | 'youtube';
export type ChatPart = { kind: 'text'; text: string } | { kind: 'emote'; url: string; alt: string };
export interface ChatBadge {
  url: string;
  title: string;
}
export interface ChatMessage {
  id: string; // platform-prefixed: 'tw:<message_id>' | 'yt:<id>'
  platform: Platform;
  userId: string;
  name: string; // already 'Naam (login)' when needed
  color: string; // '#rrggbb'
  badges: ChatBadge[];
  mod: boolean; // nutty glow
  action: boolean; // /me: text in name colour
  reply: { name: string; text: string } | null;
  parts: ChatPart[];
  streak: number | null; // non-null: render as watch-streak line, parts ignored
}
export type ChatRemoval =
  | { by: 'id'; id: string }
  | { by: 'user'; platform: Platform; userId: string }
  | { by: 'all'; platform: Platform };
export type ChatFrame =
  | { type: 'chat'; message: ChatMessage }
  | { type: 'chatRemove'; removal: ChatRemoval }
  | { type: 'chatHistory'; messages: ChatMessage[] };
