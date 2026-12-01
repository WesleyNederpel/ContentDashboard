import type { AppStatus } from '../../src/status.ts';
import type { SessionSummary } from '../../src/domain/summary.ts';
import type { DonoLinkInfo, DonoLinkState } from '../../src/donolink/link.ts';
import { createDonoLinkRow } from './donolink-row.ts';
import { getJson, UNREACHABLE } from './api.ts';
import { el } from './form.ts';
import { connectLabel, formatDateTime, twitchDetail, twitchLabel, youtubeLabel } from './model.ts';

type StatusPayload = AppStatus & { twitchFollowers: boolean; session: SessionSummary | null; donolink: DonoLinkState; donolinkInfo: DonoLinkInfo | null };
type Dot = 'ok' | 'warn' | 'bad' | 'off';

/** Builds the Twitch/YouTube login button: `/paneel` makes a link, the app's Live screen opens the browser. */
export type ConnectButton = (label: string, authPath: string) => HTMLElement;

const POLL_MS = 5000;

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

function twitchDot(s: AppStatus['twitch']): Dot {
  return s === 'connected' ? 'ok' : s === 'connecting' ? 'warn' : s === 'not_configured' ? 'off' : 'bad';
}

function youtubeDot(s: AppStatus['youtube']): Dot {
  return s === 'connected' ? 'ok' : s === 'idle' ? 'warn' : s === 'not_configured' ? 'off' : 'bad';
}

function sessionRow(session: SessionSummary | null): HTMLElement {
  if (!session) return row('Session', null, 'off', 'No open session');
  const r = row('Session', `Started ${formatDateTime(session.startedAt)}`, 'ok', 'Open');
  const counts = el('div', 'counts');
  const items: Array<[string, number]> = [
    ['Chatters', session.chatters],
    ['Messages', session.messages],
    ['Subs', session.subs],
    ['Gift subs', session.giftsubs],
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
function renderStatus(root: HTMLElement, s: StatusPayload, donolinkRow: HTMLElement, connect: ConnectButton): void {
  const overlay = s.overlayClients > 0 ? `Connected (${s.overlayClients})` : 'Not connected';
  const chat = s.chatClients > 0 ? `Connected (${s.chatClients})` : 'Not connected';
  const rows = [
    row('Twitch', twitchDetail(s.twitchLogin, s.twitch, s.twitchFollowers), twitchDot(s.twitch), twitchLabel(s.twitch), connect(connectLabel(s.twitch), '/auth/twitch')),
    row('YouTube', null, youtubeDot(s.youtube), youtubeLabel(s.youtube), connect(connectLabel(s.youtube), '/auth/youtube')),
    donolinkRow,
    row('Overlay in OBS', null, s.overlayClients > 0 ? 'ok' : 'off', overlay),
    row('Chat windows', null, s.chatClients > 0 ? 'ok' : 'off', chat),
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

/** The Status tab: connection rows polled every few seconds for as long as the tab is current. */
export function showStatus(root: HTMLElement, token: number, current: () => number, connect: ConnectButton): void {
  const live = (): boolean => token === current();
  root.replaceChildren(el('h2', undefined, 'Status'));
  const rows = el('div', 'rows');
  const err = el('p', 'error');
  err.hidden = true;
  root.append(rows, err);
  let timer: number | undefined;
  const donolink = createDonoLinkRow(() => {
    window.clearTimeout(timer);
    void tick();
  });
  const tick = async (): Promise<void> => {
    try {
      const s = await getJson<StatusPayload>('/api/status');
      if (!live()) return;
      err.hidden = true;
      rows.classList.remove('stale');
      renderStatus(rows, s, donolink.element, connect);
      donolink.update(s.donolink, s.donolinkInfo);
    } catch (e) {
      if (!live()) return;
      err.textContent = e instanceof Error ? e.message : UNREACHABLE;
      err.hidden = false;
      rows.classList.add('stale'); // old values must not look current
    }
    if (live()) {
      window.clearTimeout(timer);
      timer = window.setTimeout(tick, POLL_MS);
    }
  };
  void tick();
}
