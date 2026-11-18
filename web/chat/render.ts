import type { ChatMessage } from '../../src/chat/types.ts';

export type ViewNode = {
  tag: string;
  className?: string;
  text?: string;
  attrs?: Record<string, string>;
  style?: Record<string, string>;
  children?: ViewNode[];
};

const TWITCH_CDN = 'https://static-cdn.jtvnw.net/';
const OWN_ICONS = '/chat/icons/';

export function safeImageUrl(url: string): string | null {
  if (url.startsWith(TWITCH_CDN)) return url.length > TWITCH_CDN.length ? url : null;
  if (url.startsWith(OWN_ICONS) && !url.includes('..') && !url.includes('\\')) return url;
  return null;
}

function image(className: string, url: string, alt: string, title?: string): ViewNode | null {
  const src = safeImageUrl(url);
  if (src === null) return null;
  const attrs: Record<string, string> = { src, alt };
  if (title !== undefined) attrs.title = title;
  return { tag: 'img', className, attrs };
}

function streakLine(m: ChatMessage, streak: number): ViewNode {
  return {
    tag: 'div',
    className: 'msg streak',
    children: [
      { tag: 'strong', text: m.name },
      { tag: 'span', text: ' kijkt al ' },
      { tag: 'strong', text: String(streak) },
      { tag: 'span', text: ' streams op rij!' },
    ],
  };
}

export function renderMessage(m: ChatMessage): ViewNode {
  if (m.streak !== null) return streakLine(m, m.streak);

  const children: ViewNode[] = [];
  const push = (n: ViewNode | null): void => {
    if (n) children.push(n);
  };
  push(image('icon', `${OWN_ICONS}${m.platform === 'youtube' ? 'youtube' : 'twitch'}.svg`, ''));
  for (const b of m.badges) push(image('badge', b.url, b.title, b.title));
  children.push({ tag: 'span', className: m.mod ? 'name mod' : 'name', text: m.name, style: { color: m.color } });
  children.push({ tag: 'span', className: 'colon', text: ': ' });
  for (const p of m.parts) {
    if (p.kind === 'text') {
      const span: ViewNode = { tag: 'span', text: p.text };
      if (m.action) span.style = { color: m.color };
      children.push(span);
    } else {
      push(image('emote', p.url, p.alt));
    }
  }
  const line: ViewNode = { tag: 'div', className: 'msg', children };
  if (!m.reply) return line;
  return {
    tag: 'div',
    className: 'item',
    children: [{ tag: 'div', className: 'reply', text: `${m.reply.name}: ${m.reply.text}` }, line],
  };
}
