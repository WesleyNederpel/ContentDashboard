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

const NAME_COLORS = ['#E9A23B', '#E7C9A0', '#A9D3B2', '#F0B25A'] as const;

/** A brand colour per chatter, always the same one for the same person. */
export function nameColor(userId: string): string {
  let h = 0;
  for (const c of userId) h = (h * 31 + c.codePointAt(0)!) >>> 0;
  return NAME_COLORS[h % NAME_COLORS.length]!;
}

/** A chat line in the overlay style: name, message and emotes; bots smaller and grey. */
export function renderChatLine(m: ChatMessage): ViewNode {
  if (m.streak !== null) {
    return {
      tag: 'div',
      className: 'msg',
      children: [
        { tag: 'b', text: m.name, style: { color: nameColor(m.userId) } },
        { tag: 'span', text: ` kijkt al ${m.streak} streams op rij!` },
      ],
    };
  }
  const bot = DEFAULT_BOTS.includes(m.name.toLowerCase());
  const color = bot ? null : nameColor(m.userId);
  const children: ViewNode[] = [{ tag: 'b', text: m.name, ...(color ? { style: { color } } : {}) }, { tag: 'span', text: m.action ? ' ' : ': ' }];
  for (const p of m.parts) {
    if (p.kind === 'text') children.push({ tag: 'span', text: p.text });
    else {
      const src = safeImageUrl(p.url);
      if (src !== null) children.push({ tag: 'img', className: 'emote', attrs: { src, alt: p.alt } });
    }
  }
  return { tag: 'div', className: bot ? 'msg bot' : 'msg', children };
}
