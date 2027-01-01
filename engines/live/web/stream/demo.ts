import type { ChatFrame, ChatMessage } from '../../src/chat/types.ts';
import type { StreamDataFrame } from '../../src/domain/stream-data.ts';

const badge = (id: string, title: string) => ({ url: `https://static-cdn.jtvnw.net/badges/v1/${id}/2`, title });
const MOD = badge('3267646d-33f0-4b17-b3df-f923a41db1d0', 'Moderator');
const VIP = badge('b817aba4-fad8-49e2-b88a-7cc744dfa6ec', 'VIP');
const SUB = badge('5d9f2208-5dd8-11e7-8513-2ff4adfae661', 'Subscriber');
const PEOPLE: Record<string, { color: string; badges: ChatMessage['badges'] }> = {
  footballnlfeyenoord: { color: '#FF0000', badges: [] },
  emmajtv: { color: '#FF69B4', badges: [MOD, SUB] },
  Chimieeeeee: { color: '#0000FF', badges: [SUB] },
  donolinknl: { color: '#808080', badges: [MOD] },
  Kaasbaas_07: { color: '#00FF7F', badges: [VIP] },
};

const LINES: Array<[string, string]> = [
  ['footballnlfeyenoord', 'Jo'],
  ['emmajtv', 'avond allemaal!'],
  ['Chimieeeeee', 'heyoooo'],
  ['donolinknl', 'Volg je me al op de andere platformen? Doe nog ff!'],
  ['Chimieeeeee', 'BALLRIGHHTT'],
  ['Kaasbaas_07', 'wnr volgende fnaf stream'],
  ['Chimieeeeee', 'letsgooo'],
  ['emmajtv', 'we horen je niet 😭'],
];

/** Sample data for `?demo=1`: placing the sources in OBS without being live. */
export const DEMO_CHAT: ChatFrame = {
  type: 'chatHistory',
  messages: LINES.map(
    ([name, text], i): ChatMessage => ({
      id: `demo:${i}`,
      platform: 'twitch',
      userId: name,
      name,
      color: PEOPLE[name]!.color,
      badges: PEOPLE[name]!.badges,
      mod: false,
      action: false,
      reply: null,
      parts: [{ kind: 'text', text }],
      streak: null,
    }),
  ),
};

export const DEMO_DATA: StreamDataFrame = {
  type: 'streamData',
  latest: {
    follower: { name: 'emmajtv', amount: null },
    sub: { name: 'Chimieeeeee', amount: null },
    donation: { name: 'Kaasbaas_07', amount: 500 },
    bits: { name: 'footballnlfeyenoord', amount: 500 },
  },
  goals: {
    donation: { title: 'Nieuwe PC', target: 250_000, current: 154_500 },
    subs: { title: 'Hello Kitty', target: 75, current: 66 },
  },
};
