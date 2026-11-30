import type { CreditsSettings } from '../../src/domain/settings.ts';
import { ApiError, sendJson } from './api.ts';

export const SAVED = 'Opgeslagen. Geldt vanaf de volgende keer dat de credits starten.';

export function el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string, text?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

let uid = 0;

/** A real <label> tied to the control it wraps; returns the wrapper. */
export function field(
  labelText: string,
  input: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement,
  className = 'field',
  srExtra?: string,
): HTMLElement {
  const id = `f${++uid}`;
  input.id = id;
  const wrap = el('div', className);
  const label = el('label', undefined, labelText);
  label.htmlFor = id;
  if (srExtra) label.append(el('span', 'sr-only', `, ${srExtra}`));
  wrap.append(label, input);
  return wrap;
}

/** Messages from a failed save: `errors` list, else `error` text, else a generic line. */
export function errorMessages(data: unknown, status: number): string[] {
  const d = data as { errors?: unknown; error?: unknown } | null;
  const msgs = Array.isArray(d?.errors) ? d.errors.filter((x): x is string => typeof x === 'string') : [];
  if (msgs.length === 0) {
    msgs.push(typeof d?.error === 'string' && d.error !== '' ? d.error : `Er ging iets mis (${status}).`);
  }
  return msgs;
}

/**
 * The Opslaan button with its error list and success line. `build` returns the FULL settings to
 * PUT; `onSaved` receives the stored settings. `live` guards against a tab that was left.
 */
export function saveControls(
  build: () => CreditsSettings,
  onSaved: (stored: CreditsSettings) => void,
  live: () => boolean,
): { errors: HTMLElement; ok: HTMLElement; save: HTMLButtonElement } {
  const errors = el('ul', 'errors');
  errors.hidden = true;
  const ok = el('p', 'ok');
  ok.hidden = true;
  const save = el('button', 'button', 'Opslaan');
  save.type = 'button';
  save.addEventListener('click', async () => {
    errors.hidden = true;
    ok.hidden = true;
    save.disabled = true;
    try {
      const res = await sendJson<unknown>('PUT', '/api/settings', build());
      if (!live()) return;
      if (res.status === 200) {
        onSaved(res.data as CreditsSettings);
        ok.textContent = SAVED;
        ok.hidden = false;
      } else {
        errors.replaceChildren(...errorMessages(res.data, res.status).map((m) => el('li', undefined, m)));
        errors.hidden = false;
      }
    } catch (e) {
      if (!live()) return;
      errors.replaceChildren(el('li', undefined, e instanceof ApiError ? e.message : 'De app is niet bereikbaar.'));
      errors.hidden = false;
    } finally {
      save.disabled = false;
    }
  });
  return { errors, ok, save };
}
