import type { DonoLinkInfo, DonoLinkState } from '../../src/donolink/link.ts';
import { ApiError, sendJson } from './api.ts';
import { el, errorMessages, field } from './form.ts';
import { donolinkDetail, donolinkDot, donolinkLabel } from './model.ts';

type Answer = { donolink: DonoLinkState; donolinkInfo: DonoLinkInfo | null };

/** States where a key is stored but unusable: the form stays visible so a new key can replace it. */
const NEEDS_KEY: readonly DonoLinkState[] = ['not_configured', 'invalid_key', 'missing_scopes'];

/**
 * The DonoLink row on the Status tab. It is built once and only updated afterwards, so the status
 * poll never rebuilds the key input (typed text and focus survive). `refresh` re-reads /api/status.
 */
export function createDonoLinkRow(refresh: () => void): { element: HTMLElement; update: (s: DonoLinkState, info: DonoLinkInfo | null) => void } {
  const r = el('div', 'row');
  const left = el('div', 'dl-main');
  const name = el('div', 'name', 'DonoLink');
  const detail = el('div', 'detail');
  detail.hidden = true;

  const input = el('input');
  input.type = 'password';
  input.autocomplete = 'off';
  input.spellcheck = false;
  const save = el('button', 'button', 'Opslaan');
  save.type = 'submit';
  const form = el('form', 'dl-form');
  form.append(field('API-sleutel', input), save);
  const hint = el('p', 'hint');
  const link = el('a', undefined, 'donolink.nl/dashboard/settings');
  link.href = 'https://donolink.nl/dashboard/settings';
  link.target = '_blank';
  link.rel = 'noopener';
  hint.append('Maak een sleutel op ', link, ' met de rechten activity:read en donations:read.');
  const err = el('p', 'error');
  err.hidden = true;
  left.append(name, detail, form, hint, err);

  const right = el('div', 'value');
  const dot = el('span', 'dot');
  const label = el('span');
  const remove = el('button', 'button secondary', 'Verwijderen');
  remove.type = 'button';
  right.append(dot, label, remove);
  r.append(left, right);

  async function call(method: 'POST' | 'DELETE', body?: unknown): Promise<boolean> {
    err.hidden = true;
    save.disabled = true;
    remove.disabled = true;
    try {
      const res = await sendJson<Answer | { error?: string }>(method, '/api/donolink/key', body);
      if (res.status === 200) {
        const a = res.data as Answer;
        update(a.donolink, a.donolinkInfo);
        refresh();
        return true;
      }
      err.textContent = errorMessages(res.data, res.status)[0] ?? '';
    } catch (e) {
      err.textContent = e instanceof ApiError ? e.message : 'De app is niet bereikbaar.';
    } finally {
      save.disabled = false;
      remove.disabled = false;
    }
    err.hidden = false;
    return false;
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const key = input.value.trim();
    if (key === '') return;
    if (await call('POST', { key })) input.value = '';
  });
  remove.addEventListener('click', () => {
    if (window.confirm('DonoLink-sleutel verwijderen?')) void call('DELETE');
  });

  function update(s: DonoLinkState, info: DonoLinkInfo | null): void {
    const d = donolinkDetail(info);
    detail.textContent = d ?? '';
    detail.hidden = d === null;
    const dt = donolinkDot(s);
    dot.className = dt === 'off' ? 'dot' : `dot ${dt}`;
    label.textContent = donolinkLabel(s, info);
    const needsKey = NEEDS_KEY.includes(s);
    form.hidden = !needsKey;
    hint.hidden = !needsKey;
    remove.hidden = s === 'not_configured';
  }
  update('not_configured', null);

  return { element: r, update };
}
