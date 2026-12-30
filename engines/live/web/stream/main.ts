import type { StreamDataFrame, StreamGoal } from '../../src/domain/stream-data.ts';
import { chatList, isChatFrame } from '../chat/list.ts';
import { connectLive } from '../chat/live.ts';
import { DEMO_CHAT, DEMO_DATA } from './demo.ts';
import { dragonMarkup } from './dragon.ts';
import { goalText, labelViews, parseScene, renderChatLine, type LabelView, type LatestKey } from './view.ts';

const ROTATE_MS = 8000;
const GROW_MS = 1500;
const LOGO = '/stream/img/wn-linnen.svg';

const { scene, demo } = parseScene(location.search);
const root = document.getElementById('stream') as HTMLElement;
root.className = scene;

function add(parent: HTMLElement, tag: string, className = '', text?: string): HTMLElement {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  parent.append(node);
  return node;
}

function image(parent: HTMLElement, className: string, src: string): void {
  const img = add(parent, 'img', className) as HTMLImageElement;
  img.src = src;
  img.alt = '';
}

/** Small label with a name (and amount) under it. A name that does not fit slides back and forth. */
function labelBox(parent: HTMLElement): (v: LabelView) => void {
  const label = add(parent, 'div', 'label');
  const value = add(parent, 'div', 'value');
  const clip = add(value, 'span', 'name');
  const name = add(clip, 'span');
  const amount = add(value, 'em');
  return (v) => {
    label.textContent = v.label;
    amount.textContent = v.amount;
    amount.hidden = v.amount === '';
    name.textContent = v.name;
    const over = name.offsetWidth - clip.clientWidth;
    clip.classList.toggle('slide', over > 0);
    clip.style.setProperty('--over', `${-over}px`);
  };
}

/* ---------- goals ---------- */

const goalsEl = add(root, 'div', 'goals');

function goalBlock(kind: string, money: boolean): (g: StreamGoal | null) => void {
  const box = add(goalsEl, 'div', 'goal block');
  box.hidden = true;
  add(box, 'div', 'tape');
  const top = add(box, 'div', 'top');
  const left = add(top, 'div', 'left');
  add(left, 'div', 'label', kind);
  const title = add(left, 'div', 'title');
  const numbers = add(top, 'div', 'numbers');
  const now = add(numbers, 'span');
  const of = add(numbers, 'span', 'of');
  const track = add(box, 'div', 'track');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  track.append(svg);

  let shown: number | null = null; // the part drawn now; null = never drawn
  let frame = 0;
  const draw = (part: number): void => {
    shown = part;
    svg.innerHTML = dragonMarkup(part * track.clientWidth);
  };
  return (g) => {
    box.hidden = g === null;
    if (!g) return;
    const t = goalText(g, money);
    title.textContent = g.title;
    now.textContent = t.current;
    of.textContent = ` / ${t.target}`;
    cancelAnimationFrame(frame);
    const from = shown;
    if (from === null || from === t.part) return draw(t.part);
    const start = performance.now();
    const step = (at: number): void => {
      const p = Math.min(1, Math.max(0, (at - start) / GROW_MS));
      draw(from + (t.part - from) * (1 - (1 - p) ** 3));
      if (p < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
  };
}

const donationGoal = goalBlock('Donatiedoel', true);
const subGoal = goalBlock('Subdoel', false);

/* ---------- latest follower, sub, donation and bits ---------- */

/** Facecam: one block per label along the bottom. */
function strip(): (views: LabelView[]) => void {
  const el = add(root, 'div', 'strip');
  image(el, 'logo', LOGO);
  const blocks = new Map<LatestKey, { box: HTMLElement; set: (v: LabelView) => void }>();
  for (const key of ['follower', 'sub', 'donation', 'bits'] as const) {
    const box = add(el, 'div', 'block');
    box.hidden = true;
    add(box, 'div', 'tape');
    blocks.set(key, { box, set: labelBox(box) });
  }
  return (views) => {
    for (const [key, b] of blocks) {
      const v = views.find((x) => x.key === key);
      b.box.hidden = v === undefined;
      if (v) b.set(v);
    }
  };
}

/** Gameplay scenes: a cam frame (the inside stays see-through) with one label that takes turns. */
function camFrame(): (views: LabelView[]) => void {
  const cam = add(root, 'div', 'cam');
  add(cam, 'div', 'tape');
  image(add(cam, 'div', 'logo'), '', LOGO);
  const bar = add(cam, 'div', 'bar');
  const text = add(bar, 'div', 'text');
  const set = labelBox(text);
  const dots = add(bar, 'div', 'dots');
  let views: LabelView[] = [];
  let at = 0;
  let timer: ReturnType<typeof setInterval> | undefined;
  const show = (): void => {
    const v = views[at];
    text.hidden = v === undefined;
    if (v) set(v);
    dots.replaceChildren();
    if (views.length > 1) views.forEach((_, i) => add(dots, 'i', i === at ? 'on' : ''));
  };
  const turn = (): void => {
    clearInterval(timer);
    timer = setInterval(() => {
      if (views.length < 2) return;
      at = (at + 1) % views.length;
      show();
    }, ROTATE_MS);
  };
  return (next) => {
    const key = (v: LabelView): string => `${v.key}|${v.name}|${v.amount}`;
    const old = new Set(views.map(key));
    const showing = views[at]?.key;
    // Something new gets the label right away; otherwise the current one stays.
    const fresh = views.length > 0 ? next.findIndex((v) => !old.has(key(v))) : -1;
    views = next;
    at = Math.max(0, fresh >= 0 ? fresh : next.findIndex((v) => v.key === showing));
    show();
    if (fresh >= 0 || timer === undefined) turn();
  };
}

const setLatest = scene === 'facecam' ? strip() : camFrame();

/* ---------- chat ---------- */

const chat = add(root, 'div', 'chat');
add(chat, 'div', 'tag', 'chat');
const applyChat = chatList(add(chat, 'div', 'msgs'), renderChatLine);

if (scene === 'wos') {
  const join = add(root, 'div', 'join block');
  add(join, 'div', 'tape');
  const text = add(join, 'div');
  text.append('Speel mee', document.createElement('br'), 'in de ');
  add(text, 'em', '', 'chat!');
}

image(root, 'dragon', '/stream/img/draak-slapend.svg');

/* ---------- data ---------- */

function applyData(d: StreamDataFrame): void {
  donationGoal(d.goals.donation);
  subGoal(d.goals.subs);
  setLatest(labelViews(d.latest));
}

function onFrame(frame: unknown): void {
  if (isChatFrame(frame)) applyChat(frame);
  else if ((frame as { type?: unknown } | null)?.type === 'streamData') applyData(frame as StreamDataFrame);
}

// Widths are measured (sliding names, track), so the fonts have to be there first.
void Promise.allSettled([document.fonts.load('800 20px Bricolage'), document.fonts.load('400 20px Figtree')]).then(() => {
  if (demo) {
    onFrame(DEMO_CHAT);
    onFrame(DEMO_DATA);
  } else connectLive('stream', onFrame);
});
