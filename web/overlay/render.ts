import type { CreditsPayload, CreditsSection } from '../../src/domain/snapshot.ts';

const DEFAULT_ACCENT = '#F2711C';

/** Only a plain hex colour is allowed into the stylesheet variable. */
export function safeAccent(value: unknown): string {
  return typeof value === 'string' && /^#[0-9a-fA-F]{3,8}$/.test(value) ? value : DEFAULT_ACCENT;
}

export function safeWidthPct(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 10 && value <= 100 ? value : 38;
}

export function safeSide(value: unknown): 'left' | 'right' {
  return value === 'left' ? 'left' : 'right';
}

export function safeOpacity(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1 ? value : 0.78;
}

export function safeGap(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 40 && value <= 300 ? value : 120;
}

function el(doc: Document, tag: string, className: string, text?: string): HTMLElement {
  const node = doc.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text; // never innerHTML: names are user-controlled
  return node;
}

function renderSection(doc: Document, section: CreditsSection): HTMLElement {
  if ('rows' in section) {
    const wrap = el(doc, 'section', 'section');
    wrap.append(el(doc, 'h2', 'section-title', section.title));
    for (const row of section.rows) {
      const line = el(doc, 'div', 'row');
      if (row.rank !== undefined) line.append(el(doc, 'span', 'rank', String(row.rank)));
      line.append(el(doc, 'span', 'name', row.name));
      if (row.detail !== '') line.append(el(doc, 'span', 'detail', row.detail));
      wrap.append(line);
    }
    return wrap;
  }
  const wrap = el(doc, 'section', section.key === 'opening' ? 'intro' : 'outro');
  wrap.append(el(doc, 'h1', 'title-big', section.title));
  if (section.subtitle) wrap.append(el(doc, 'p', 'subtitle', section.subtitle));
  return wrap;
}

/** Builds the full DOM of the credits before the run starts; nothing is added or measured-and-changed while scrolling. */
export function renderCredits(p: CreditsPayload, column: HTMLElement): void {
  const doc = column.ownerDocument;
  const root = doc.documentElement;
  root.style.setProperty('--accent', safeAccent(p.style?.accent));
  root.style.setProperty('--width-pct', String(safeWidthPct(p.style?.widthPct)));
  root.style.setProperty('--backdrop-opacity', String(safeOpacity(p.style?.backdropOpacity)));
  root.style.setProperty('--section-gap', `${safeGap(p.style?.sectionGapPx)}px`);
  root.classList.toggle('side-left', safeSide(p.style?.side) === 'left');
  column.replaceChildren(...p.sections.map((s) => renderSection(doc, s)));
}
