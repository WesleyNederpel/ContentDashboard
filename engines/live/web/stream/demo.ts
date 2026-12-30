import type { ChatFrame, ChatMessage } from '../../src/chat/types.ts';
import type { StreamDataFrame } from '../../src/domain/stream-data.ts';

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
      color: '#ffffff',
      badges: [],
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
