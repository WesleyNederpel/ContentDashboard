import { FIELD_LABELS, type CreditsSettings, type SectionSetting } from '../../src/domain/settings.ts';
import type { DonoLinkState } from '../../src/donolink/link.ts';
import { getJson } from './api.ts';
import { el, field, saveControls } from './form.ts';
import { donationsNote, moveItem, parseExcluded, sectionLabel } from './model.ts';

function textInput(value: string, onInput: (v: string) => void, max: number): HTMLInputElement {
  const i = el('input');
  i.type = 'text';
  i.value = value;
  i.maxLength = max;
  i.addEventListener('input', () => onInput(i.value));
  return i;
}

/**
 * The Credits tab. Settings are loaded each time the tab is shown (so the Vormgeving tab's saved
 * changes are never overwritten), and the full settings object is sent back on save.
 */
export function showCredits(root: HTMLElement, token: number, current: () => number): void {
  const live = (): boolean => token === current();
  root.replaceChildren(el('h2', undefined, 'Credits'), el('p', 'muted', 'Laden...'));

  void (async () => {
    let loaded: CreditsSettings;
    try {
      loaded = await getJson<CreditsSettings>('/api/settings');
    } catch (e) {
      if (!live()) return;
      root.replaceChildren(
        el('h2', undefined, 'Credits'),
        el('p', 'error', e instanceof Error ? e.message : 'De app is niet bereikbaar.'),
      );
      return;
    }
    // The note under Donateurs needs the DonoLink state; without it (fetch failed) no note is shown.
    const donolink = await getJson<{ donolink: DonoLinkState }>('/api/status').then((s) => s.donolink, () => null);
    if (live()) build(root, loaded, live, donolink);
  })();
}

function build(root: HTMLElement, loaded: CreditsSettings, live: () => boolean, donolink: DonoLinkState | null): void {
  let base = loaded;
  let sections: SectionSetting[] = loaded.sections.map((s) => ({ ...s }));
  const text = {
    openingTitle: loaded.openingTitle,
    openingSubtitle: loaded.openingSubtitle,
    closingTitle: loaded.closingTitle,
    closingSubtitle: loaded.closingSubtitle,
  };
  let includeGifted = loaded.includeGiftedInSubs;
  let excludedText = loaded.extraExcluded.join('\n');

  const list = el('div', 'section-list');
  let dragFrom = -1;

  function move(from: number, to: number, focusAfter = false): void {
    sections = moveItem(sections, from, to);
    renderList();
    if (focusAfter) (list.children[to] as HTMLElement | undefined)?.focus();
  }

  function sectionRow(s: SectionSetting, index: number): HTMLElement {
    const row = el('div', 'section-row');
    row.tabIndex = 0;
    row.setAttribute('role', 'group');
    row.setAttribute(
      'aria-label',
      `${sectionLabel(s.key)}, plek ${index + 1} van ${sections.length}. Alt plus pijltje omhoog of omlaag verplaatst.`,
    );

    const handle = el('span', 'handle', '⋮⋮');
    handle.draggable = true;
    handle.title = 'Sleep om te verplaatsen';
    handle.addEventListener('dragstart', (e) => {
      dragFrom = index;
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', String(index));
        e.dataTransfer.setDragImage(row, 16, 16);
      }
      row.classList.add('dragging');
    });
    handle.addEventListener('dragend', () => {
      dragFrom = -1;
      row.classList.remove('dragging');
      for (const r of list.children) r.classList.remove('over');
    });
    row.addEventListener('dragover', (e) => {
      if (dragFrom < 0) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
      row.classList.add('over');
    });
    row.addEventListener('dragleave', () => row.classList.remove('over'));
    row.addEventListener('drop', (e) => {
      e.preventDefault();
      const from = dragFrom;
      dragFrom = -1;
      if (from >= 0) move(from, index);
    });
    row.addEventListener('keydown', (e) => {
      if (e.target !== row || !e.altKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
      e.preventDefault();
      const to = index + (e.key === 'ArrowUp' ? -1 : 1);
      if (to < 0 || to >= sections.length) return;
      move(index, to, true);
    });

    const name = el('div', 'section-name', sectionLabel(s.key));

    const enabled = el('input');
    enabled.type = 'checkbox';
    enabled.checked = s.enabled;
    enabled.addEventListener('change', () => {
      s.enabled = enabled.checked;
    });
    const enabledField = field('aan', enabled, 'field inline');

    // Nieuwe volgers shows everyone, so it has no Aantal field; an empty placeholder keeps the Titel input aligned.
    let limitField: HTMLElement;
    if (s.key === 'followers') {
      limitField = el('div', 'field narrow');
      limitField.setAttribute('aria-hidden', 'true');
    } else {
      const limit = el('input');
      limit.type = 'number';
      limit.min = '1';
      limit.max = '10';
      limit.step = '1';
      limit.value = String(s.limit);
      limit.addEventListener('input', () => {
        s.limit = limit.value === '' ? Number.NaN : Number(limit.value);
      });
      limitField = field('Aantal', limit, 'field narrow', sectionLabel(s.key));
    }

    const title = textInput(s.title, (v) => { s.title = v; }, 60);
    const titleField = field('Titel', title, 'field grow', sectionLabel(s.key));

    row.append(handle, name, enabledField, limitField, titleField);
    const note = s.key === 'donations' ? donationsNote(donolink) : null;
    if (note) row.append(el('p', 'section-note', note));
    return row;
  }

  function renderList(): void {
    list.replaceChildren(...sections.map(sectionRow));
  }
  renderList();

  const texts = el('div', 'text-grid');
  texts.append(
    field(FIELD_LABELS.openingTitle, textInput(text.openingTitle, (v) => { text.openingTitle = v; }, 60)),
    field(FIELD_LABELS.openingSubtitle, textInput(text.openingSubtitle, (v) => { text.openingSubtitle = v; }, 80)),
    field(FIELD_LABELS.closingTitle, textInput(text.closingTitle, (v) => { text.closingTitle = v; }, 60)),
    field(FIELD_LABELS.closingSubtitle, textInput(text.closingSubtitle, (v) => { text.closingSubtitle = v; }, 80)),
  );

  const gifted = el('input');
  gifted.type = 'checkbox';
  gifted.checked = includeGifted;
  gifted.addEventListener('change', () => {
    includeGifted = gifted.checked;
  });
  const giftedField = field(FIELD_LABELS.includeGiftedInSubs, gifted, 'field inline');

  const excluded = el('textarea');
  excluded.rows = 5;
  excluded.value = excludedText;
  excluded.addEventListener('input', () => {
    excludedText = excluded.value;
  });
  const excludedField = field(FIELD_LABELS.extraExcluded, excluded);
  excludedField.append(el('p', 'hint', 'Een account per regel. Bekende bots zijn al uitgesloten.'));

  const { errors, ok, save } = saveControls(
    () => ({
      ...base,
      sections: sections.map((s) => ({ ...s })),
      ...text,
      includeGiftedInSubs: includeGifted,
      extraExcluded: parseExcluded(excludedText),
    }),
    (stored) => {
      base = stored;
    },
    live,
  );

  root.replaceChildren(
    el('h2', undefined, 'Credits'),
    el('h3', undefined, 'Secties'),
    el('p', 'muted', 'Sleep een sectie of gebruik Alt plus pijltje omhoog of omlaag om de volgorde te wijzigen.'),
    list,
    el('h3', undefined, 'Teksten'),
    texts,
    el('h3', undefined, 'Lijsten'),
    giftedField,
    excludedField,
    errors,
    ok,
    save,
  );
}
