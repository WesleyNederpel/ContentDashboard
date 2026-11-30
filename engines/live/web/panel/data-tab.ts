import type { SessionSummary } from '../../src/domain/summary.ts';
import type { CreditsPayload } from '../../src/domain/snapshot.ts';
import { ApiError, getJson, sendJson } from './api.ts';
import { el, errorMessages } from './form.ts';
import { formatDateTime, originLabel, sessionLine } from './model.ts';

interface SessionDetail {
  session: SessionSummary;
  snapshots: Array<{ id: number; createdAt: string }>;
}

const CLOSE_CONFIRM = 'Dit sluit de huidige sessie. Doorgaan?';
const START_CONFIRM = 'Hiermee start een nieuwe sessie; een open sessie wordt eerst gesloten. Doorgaan?';
const START_CONFIRM_LIVE =
  'Er loopt nu een stream. Hiermee start een nieuwe sessie; de huidige sessie wordt eerst gesloten en de eindcredits bevatten dan alleen het deel na deze klik. Doorgaan?';

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : 'De app is niet bereikbaar.';
}

/** A snapshot as plain text: each section title followed by its rows. Built with textContent only. */
function snapshotText(payload: CreditsPayload): string {
  const blocks: string[] = [];
  for (const section of payload.sections) {
    const lines = [section.title];
    if ('rows' in section) {
      for (const r of section.rows) lines.push(`${r.rank !== undefined ? `${r.rank}. ` : ''}${r.name}${r.detail ? ` - ${r.detail}` : ''}`);
    } else if (section.subtitle) lines.push(section.subtitle);
    blocks.push(lines.join('\n'));
  }
  return blocks.join('\n\n');
}

/** The Gegevens tab: current session with manual control, the 50 newest sessions and their shown credits. */
export function showData(root: HTMLElement, token: number, current: () => number): void {
  const live = (): boolean => token === current();
  const errors = el('ul', 'errors');
  errors.hidden = true;
  const top = el('div', 'rows');
  const list = el('div', 'rows');
  const detail = el('div', 'session-detail');
  root.replaceChildren(el('h2', undefined, 'Gegevens'), top, errors, el('h3', undefined, 'Sessies'), list, detail);

  const showErrors = (msgs: string[]): void => {
    errors.replaceChildren(...msgs.map((m) => el('li', undefined, m)));
    errors.hidden = false;
  };

  async function act(path: string, confirmText: string): Promise<void> {
    if (!confirm(confirmText)) return;
    errors.hidden = true;
    try {
      const res = await sendJson<unknown>('POST', path);
      if (!live()) return;
      if (res.status < 200 || res.status >= 300) showErrors(errorMessages(res.data, res.status));
    } catch (e) {
      if (!live()) return;
      showErrors([message(e)]);
    }
    await load();
  }

  async function openSession(id: number): Promise<void> {
    detail.replaceChildren(el('p', 'muted', 'Laden...'));
    try {
      const d = await getJson<SessionDetail>(`/api/sessions/${id}`);
      if (!live()) return;
      const box = el('div', 'rows');
      box.append(el('h3', undefined, 'Getoonde credits'));
      if (d.snapshots.length === 0) box.append(el('p', 'muted', 'Voor deze sessie zijn nog geen credits getoond.'));
      const output = el('pre', 'snapshot-text');
      output.hidden = true;
      for (const s of d.snapshots) {
        const b = el('button', 'button secondary', formatDateTime(s.createdAt));
        b.type = 'button';
        b.addEventListener('click', async () => {
          try {
            const payload = await getJson<CreditsPayload>(`/api/snapshots/${s.id}`);
            if (!live()) return;
            output.textContent = snapshotText(payload);
            output.hidden = false;
          } catch (e) {
            if (live()) showErrors([message(e)]);
          }
        });
        box.append(b);
      }
      detail.replaceChildren(el('h3', undefined, `Sessie van ${formatDateTime(d.session.startedAt)}`), box, output);
    } catch (e) {
      if (live()) detail.replaceChildren(el('p', 'error', message(e)));
    }
  }

  function sessionRow(s: SessionSummary): HTMLElement {
    const r = el('div', 'row');
    const left = el('div');
    left.append(el('div', 'name', originLabel(s.origin)), el('div', 'detail', sessionLine(s)));
    const open = el('button', 'button', 'Bekijk');
    open.type = 'button';
    open.addEventListener('click', () => void openSession(s.id));
    r.append(left, open);
    return r;
  }

  function renderTop(open: SessionSummary | null): void {
    const controls = el('div', 'row');
    const left = el('div');
    left.append(el('div', 'name', open ? 'Huidige sessie' : 'Geen open sessie'));
    if (open) left.append(el('div', 'detail', sessionLine(open)));
    const buttons = el('div', 'value');
    if (open) {
      const close = el('button', 'button secondary', 'Sessie afsluiten');
      close.type = 'button';
      close.addEventListener('click', () => void act(`/api/sessions/${open.id}/close`, CLOSE_CONFIRM));
      buttons.append(close);
    }
    const start = el('button', 'button', 'Nieuwe sessie starten');
    start.type = 'button';
    start.addEventListener('click', () => void act('/api/sessions', open?.origin === 'stream_online' ? START_CONFIRM_LIVE : START_CONFIRM));
    buttons.append(start);
    controls.append(left, buttons);
    top.replaceChildren(controls);
  }

  async function load(): Promise<void> {
    try {
      const { sessions } = await getJson<{ sessions: SessionSummary[] }>('/api/sessions');
      if (!live()) return;
      renderTop(sessions.find((s) => s.endedAt === null) ?? null);
      list.replaceChildren(...(sessions.length === 0 ? [el('p', 'muted', 'Nog geen sessies.')] : sessions.map(sessionRow)));
    } catch (e) {
      if (live()) showErrors([message(e)]);
    }
  }

  void load();
}
