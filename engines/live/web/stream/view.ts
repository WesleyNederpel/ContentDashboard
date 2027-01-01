import type { ChatMessage } from '../../src/chat/types.ts';
import { DEFAULT_BOTS } from '../../src/domain/settings.ts';
import type { LatestItem, StreamDataFrame, StreamGoal } from '../../src/domain/stream-data.ts';
import { safeImageUrl, type ViewNode } from '../chat/render.ts';

export const SCENES = ['facecam', 'gameplay', 'wos'] as const;
export type Scene = (typeof SCENES)[number];

export function parseScene(search: string): { scene: Scene; demo: boolean } {
  const q = new URLSearchParams(search);
  const s = q.get('scene');
  return { scene: SCENES.find((x) => x === s) ?? 'facecam', demo: q.get('demo') === '1' };
}

export type LatestKey = keyof StreamDataFrame['latest'];
export interface LabelView {
  key: LatestKey;
  label: string;
  name: string;
  amount: string;
}

const LABELS: Array<[LatestKey, string]> = [
  ['follower', 'Nieuwste volger'],
  ['sub', 'Nieuwste sub'],
  ['donation', 'Laatste donatie'],
  ['bits', 'Laatste bits'],
];

const whole = new Intl.NumberFormat('nl-NL', { maximumFractionDigits: 0 });
const cents = new Intl.NumberFormat('nl-NL', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function amountText(key: LatestKey, item: LatestItem): string {
  if (item.amount === null) return '';
  return key === 'donation' ? `€${cents.format(item.amount / 100)}` : whole.format(item.amount);
}

/** The labels that have something to show, in fixed order. */
export function labelViews(latest: StreamDataFrame['latest']): LabelView[] {
  const out: LabelView[] = [];
  for (const [key, label] of LABELS) {
    const item = latest[key];
    if (item) out.push({ key, label, name: item.name ?? 'Anoniem', amount: amountText(key, item) });
  }
  return out;
}

export interface GoalText {
  current: string;
  target: string;
  /** 0 to 1 */
  part: number;
}

/** Euros are rounded down, so a goal never looks reached too early. */
export function goalText(g: StreamGoal, money: boolean): GoalText {
  const n = (v: number): string => whole.format(money ? Math.floor(v / 100) : v);
  return {
    current: g.current === null ? '–' : `${money ? '€' : ''}${n(g.current)}`,
    target: n(g.target),
    part: g.current === null || g.target <= 0 ? 0 : Math.min(1, Math.max(0, g.current / g.target)),
  };
}

const CHAT_BG = luminance([42, 44, 46]);
const MIN_CONTRAST = 4;

function luminance(rgb: readonly number[]): number {
  const [r, g, b] = rgb.map((v) => {
    const c = v / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}

/** The chatter's own colour; one that is too dark for the chat background is mixed with white until it reads. */
export function readableColor(hex: string): string {
  if (!/^#[0-9a-f]{6}$/i.test(hex)) return '#F1E9DC';
  const rgb = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  for (let mix = 0; mix <= 1; mix += 0.05) {
    const c = rgb.map((v) => Math.round(v + (255 - v) * mix));
    if ((luminance(c) + 0.05) / (CHAT_BG + 0.05) >= MIN_CONTRAST) return `#${c.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
  }
  return '#ffffff';
}

/** A chat line in the overlay style: badges, name in the chatter's colour, message and emotes; bots smaller and grey. */
export function renderChatLine(m: ChatMessage): ViewNode {
  const bot = DEFAULT_BOTS.includes(m.name.toLowerCase());
  const color = readableColor(m.color);
  const children: ViewNode[] = [];
  const image = (className: string, url: string, alt: string): void => {
    const src = safeImageUrl(url);
    if (src !== null) children.push({ tag: 'img', className, attrs: { src, alt } });
  };
  for (const b of m.badges) image('badge', b.url, b.title);
  children.push({ tag: 'b', text: m.name, ...(bot ? {} : { style: { color } }) });
  if (m.streak !== null) {
    children.push({ tag: 'span', text: ` kijkt al ${m.streak} streams op rij!` });
    return { tag: 'div', className: 'msg', children };
  }
  children.push({ tag: 'span', text: m.action ? ' ' : ': ' });
  for (const p of m.parts) {
    if (p.kind === 'text') children.push({ tag: 'span', text: p.text, ...(m.action && !bot ? { style: { color } } : {}) });
    else image('emote', p.url, p.alt);
  }
  return { tag: 'div', className: bot ? 'msg bot' : 'msg', children };
}
