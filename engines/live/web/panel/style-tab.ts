import type { CreditsSettings } from '../../src/domain/settings.ts';
import type { CreditsPayload } from '../../src/domain/snapshot.ts';
import { getJson, sendJson, UNREACHABLE } from './api.ts';
import { el, errorMessages, field, saveControls } from './form.ts';
import { fieldLabel } from './model.ts';
import { mountPreview } from './preview.ts';

const DEBOUNCE_MS = 300;

function slider(min: number, max: number, step: number, value: number): HTMLInputElement {
  const i = el('input');
  i.type = 'range';
  i.min = String(min);
  i.max = String(max);
  i.step = String(step);
  i.value = String(value);
  return i;
}

/**
 * The Style tab. Settings are loaded each time the tab is shown; only the style fields are
 * changed and the full settings object is sent back on save. Every change (debounced) fetches a
 * test payload for the draft from /api/preview and plays it in the preview; nothing is saved
 * until Save.
 */
export function showStyle(root: HTMLElement, token: number, current: () => number): void {
  const live = (): boolean => token === current();
  root.replaceChildren(el('h2', undefined, 'Style'), el('p', 'muted', 'Loading...'));

  void (async () => {
    let loaded: CreditsSettings;
    try {
      loaded = await getJson<CreditsSettings>('/api/settings');
    } catch (e) {
      if (!live()) return;
      root.replaceChildren(
        el('h2', undefined, 'Style'),
        el('p', 'error', e instanceof Error ? e.message : UNREACHABLE),
      );
      return;
    }
    if (live()) build(root, loaded, live);
  })();
}

function build(root: HTMLElement, loaded: CreditsSettings, live: () => boolean): void {
  let base = loaded;
  const draft = {
    accent: loaded.accent,
    speedPxPerSec: loaded.speedPxPerSec,
    widthPct: loaded.widthPct,
    side: loaded.side,
    backdropOpacity: loaded.backdropOpacity,
    sectionGapPx: loaded.sectionGapPx,
  };

  const previewBox = el('div');
  const previewErrors = el('ul', 'errors');
  previewErrors.hidden = true;
  const preview = mountPreview(previewBox);
  let lastPayload: CreditsPayload | null = null;
  let requestId = 0;
  let timer: number | undefined;

  const full = (): CreditsSettings => ({ ...base, ...draft });

  async function refresh(): Promise<void> {
    const my = ++requestId;
    try {
      const res = await sendJson<unknown>('POST', '/api/preview', { settings: full() });
      if (my !== requestId || !live()) return;
      if (res.status === 200) {
        previewErrors.hidden = true;
        lastPayload = res.data as CreditsPayload;
        preview.play(lastPayload);
      } else {
        previewErrors.replaceChildren(...errorMessages(res.data, res.status).map((m) => el('li', undefined, m)));
        previewErrors.hidden = false;
      }
    } catch (e) {
      if (my !== requestId || !live()) return;
      previewErrors.replaceChildren(el('li', undefined, e instanceof Error ? e.message : UNREACHABLE));
      previewErrors.hidden = false;
    }
  }

  function schedule(): void {
    if (timer !== undefined) window.clearTimeout(timer);
    timer = window.setTimeout(() => void refresh(), DEBOUNCE_MS);
  }

  function sliderField(label: string, input: HTMLInputElement, format: (n: number) => string, set: (n: number) => void): HTMLElement {
    const out = el('output', 'value-out', format(Number(input.value)));
    input.addEventListener('input', () => {
      const n = Number(input.value);
      out.textContent = format(n);
      set(n);
      schedule();
    });
    const wrap = field(label, input, 'field slider');
    wrap.append(out);
    return wrap;
  }

  const accent = el('input');
  accent.type = 'color';
  accent.value = draft.accent.toLowerCase();
  accent.addEventListener('input', () => {
    draft.accent = accent.value;
    schedule();
  });

  const side = el('select');
  for (const [value, label] of [['right', 'Right'], ['left', 'Left']] as const) {
    const o = el('option', undefined, label);
    o.value = value;
    side.append(o);
  }
  side.value = draft.side;
  side.addEventListener('change', () => {
    draft.side = side.value === 'left' ? 'left' : 'right';
    schedule();
  });

  const controls = el('div', 'style-controls');
  controls.append(
    field(fieldLabel('accent'), accent),
    sliderField(fieldLabel('speedPxPerSec'), slider(10, 200, 5, draft.speedPxPerSec), (n) => `${n} px/s`, (n) => { draft.speedPxPerSec = n; }),
    sliderField(fieldLabel('widthPct'), slider(20, 60, 1, draft.widthPct), (n) => `${n} %`, (n) => { draft.widthPct = n; }),
    field(fieldLabel('side'), side),
    sliderField(fieldLabel('backdropOpacity'), slider(0, 100, 1, Math.round(draft.backdropOpacity * 100)), (n) => `${n} %`, (n) => { draft.backdropOpacity = n / 100; }),
    sliderField(fieldLabel('sectionGapPx'), slider(40, 300, 5, draft.sectionGapPx), (n) => `${n} px`, (n) => { draft.sectionGapPx = n; }),
  );

  const replay = el('button', 'button secondary', 'Replay');
  replay.type = 'button';
  replay.addEventListener('click', () => {
    if (lastPayload) preview.play(lastPayload);
    else void refresh();
  });

  const { errors, ok, save } = saveControls(
    full,
    (stored) => {
      base = stored;
    },
    live,
  );

  root.replaceChildren(
    el('h2', undefined, 'Style'),
    el('p', 'muted', 'The preview updates right away. Nothing is saved until you click Save.'),
    previewBox,
    previewErrors,
    replay,
    controls,
    errors,
    ok,
    save,
  );
  void refresh();
}
