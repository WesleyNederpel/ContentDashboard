import type { AppStatus } from '../../src/status.ts';
import type { SessionSummary } from '../../src/domain/summary.ts';
import type { DonoLinkInfo, DonoLinkState } from '../../src/donolink/link.ts';
import { createDonoLinkRow } from './donolink-row.ts';
import { getJson } from './api.ts';
import { showCredits } from './credits-tab.ts';
import { showData } from './data-tab.ts';
import { showStyle } from './style-tab.ts';
import { showTest } from './test-tab.ts';
import { TABS, TAB_LABELS, connectLabel, formatDateTime, tabFromHash, twitchDetail, twitchLabel, youtubeLabel, type TabId } from './model.ts';

type StatusPayload = AppStatus & { twitchFollowers: boolean; session: SessionSummary | null; donolink: DonoLinkState; donolinkInfo: DonoLinkInfo | null };
type Dot = 'ok' | 'warn' | 'bad' | 'off';

const POLL_MS = 5000;
const tabsEl = document.getElementById('tabs')!;
const view = document.getElementById('view')!;
let timer: number | undefined;
let generation = 0;

function el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string, text?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderTabs(active: TabId): void {
  tabsEl.replaceChildren(
    ...TABS.map((id) => {
      const a = el('a', undefined, TAB_LABELS[id]);
      a.href = `#${id}`;
      if (id === active) a.setAttribute('aria-current', 'page');
      return a;
    }),
  );
}

function row(name: string, detail: string | null, dot: Dot, value: string, action?: HTMLElement): HTMLElement {
  const r = el('div', 'row');
  const left = el('div');
  left.append(el('div', 'name', name));
  if (detail) left.append(el('div', 'detail', detail));
  const right = el('div', 'value');
  right.append(el('span', dot === 'off' ? 'dot' : `dot ${dot}`), el('span', undefined, value));
  if (action) right.append(action);
  r.append(left, right);
  return r;
}

function connectButton(label: string, href: string): HTMLAnchorElement {
  const a = el('a', 'button', label);
  a.href = href;
  a.target = '_blank';
  a.rel = 'noopener';
  return a;
}

function twitchDot(s: AppStatus['twitch']): Dot {
  return s === 'connected' ? 'ok' : s === 'connecting' ? 'warn' : s === 'not_configured' ? 'off' : 'bad';
}

function youtubeDot(s: AppStatus['youtube']): Dot {
  return s === 'connected' ? 'ok' : s === 'idle' ? 'warn' : s === 'not_configured' ? 'off' : 'bad';
}

function sessionRow(session: SessionSummary | null): HTMLElement {
  if (!session) return row('Sessie', null, 'off', 'Geen open sessie');
  const r = row('Sessie', `Gestart ${formatDateTime(session.startedAt)}`, 'ok', 'Open');
  const counts = el('div', 'counts');
  const items: Array<[string, number]> = [
    ['Chatters', session.chatters],
    ['Berichten', session.messages],
    ['Subs', session.subs],
    ['Giftsubs', session.giftsubs],
    ['Bits', session.bits],
  ];
  for (const [label, n] of items) {
    const span = el('span', undefined, `${label} `);
    span.append(el('b', undefined, String(n)));
    counts.append(span);
  }
  r.firstElementChild!.append(counts);
  return r;
}

/**
 * Fills the rows. The DonoLink row is created once by the caller and kept in place (replacing it
 * would drop the key input's text and focus); every other row is replaced in its slot.
 */
function renderStatus(root: HTMLElement, s: StatusPayload, donolinkRow: HTMLElement): void {
  const overlay = s.overlayClients > 0 ? `Verbonden (${s.overlayClients})` : 'Niet verbonden';
  const chat = s.chatClients > 0 ? `Verbonden (${s.chatClients})` : 'Niet verbonden';
  const rows = [
    row('Twitch', twitchDetail(s.twitchLogin, s.twitch, s.twitchFollowers), twitchDot(s.twitch), twitchLabel(s.twitch), connectButton(connectLabel(s.twitch), '/auth/twitch')),
    row('YouTube', null, youtubeDot(s.youtube), youtubeLabel(s.youtube), connectButton(connectLabel(s.youtube), '/auth/youtube')),
    donolinkRow,
    row('Overlay in OBS', null, s.overlayClients > 0 ? 'ok' : 'off', overlay),
    row('Chat-vensters', null, s.chatClients > 0 ? 'ok' : 'off', chat),
    sessionRow(s.session),
  ];
  if (root.children.length !== rows.length) {
    root.replaceChildren(...rows);
    return;
  }
  rows.forEach((next, i) => {
    if (next !== donolinkRow) root.children[i]!.replaceWith(next);
  });
}

function stopPolling(): void {
  if (timer !== undefined) window.clearTimeout(timer);
  timer = undefined;
}

function showStatus(): void {
  const my = ++generation;
  view.replaceChildren(el('h2', undefined, 'Status'));
  const rows = el('div', 'rows');
  const err = el('p', 'error');
  err.hidden = true;
  view.append(rows, err);
  const donolink = createDonoLinkRow(() => {
    window.clearTimeout(timer);
    void tick();
  });
  const tick = async (): Promise<void> => {
    try {
      const s = await getJson<StatusPayload>('/api/status');
      if (my !== generation) return;
      err.hidden = true;
      rows.classList.remove('stale');
      renderStatus(rows, s, donolink.element);
      donolink.update(s.donolink, s.donolinkInfo);
    } catch (e) {
      if (my !== generation) return;
      err.textContent = e instanceof Error ? e.message : 'De app is niet bereikbaar.';
      err.hidden = false;
      rows.classList.add('stale'); // old values must not look current
    }
    if (my === generation) {
      window.clearTimeout(timer);
      timer = window.setTimeout(tick, POLL_MS);
    }
  };
  void tick();
}

function route(): void {
  const id = tabFromHash(location.hash);
  stopPolling();
  renderTabs(id);
  if (id === 'status') showStatus();
  else if (id === 'credits') showCredits(view, ++generation, () => generation);
  else if (id === 'vormgeving') showStyle(view, ++generation, () => generation);
  else if (id === 'gegevens') showData(view, ++generation, () => generation);
  else showTest(view, ++generation, () => generation);
}

window.addEventListener('hashchange', route);
route();
