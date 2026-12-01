import { safeUrl } from './screens/activity-model.ts';
import { el } from './dom.ts';

/** The small Markdown subset of the log notes, as data: the DOM code builds nodes from it (never innerHTML). */
export type Inline =
  | { type: 'text'; text: string }
  | { type: 'bold'; children: Inline[] }
  | { type: 'code'; text: string }
  | { type: 'wiki'; text: string }
  /** href is null when the target is not http(s): shown as plain text. */
  | { type: 'link'; text: string; href: string | null };

export type Block =
  | { type: 'heading'; level: number; inline: Inline[] }
  | { type: 'paragraph'; inline: Inline[] }
  | { type: 'list'; items: Inline[][] }
  | { type: 'code'; text: string }
  | { type: 'table'; header: Inline[][]; rows: Inline[][][] };

const TOKEN = /\*\*(.+?)\*\*|`([^`]+)`|\[\[([^\]|]+)(?:\|([^\]]+))?\]\]|\[([^\]]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)/g;

export function markdownInline(s: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  const text = (t: string): void => {
    if (t) out.push({ type: 'text', text: t });
  };
  for (const m of s.matchAll(TOKEN)) {
    text(s.slice(last, m.index));
    last = m.index + m[0].length;
    if (m[1] !== undefined) out.push({ type: 'bold', children: markdownInline(m[1]) });
    else if (m[2] !== undefined) out.push({ type: 'code', text: m[2] });
    else if (m[3] !== undefined) out.push({ type: 'wiki', text: m[4] ?? m[3] });
    else out.push({ type: 'link', text: m[5]!, href: safeUrl(m[6]) || null });
  }
  text(s.slice(last));
  return out;
}

export function markdownBlocks(md: string): Block[] {
  const out: Block[] = [];
  let code: string[] | null = null;
  let list: Inline[][] | null = null;
  let table: string[] = [];
  const flushList = (): void => {
    if (list) out.push({ type: 'list', items: list });
    list = null;
  };
  const flushTable = (): void => {
    if (!table.length) return;
    const cells = table
      .filter((r) => !/^\|[\s|:-]+\|$/.test(r))
      .map((r) => r.slice(1, -1).split('|').map((c) => markdownInline(c.trim())));
    table = [];
    if (cells.length) out.push({ type: 'table', header: cells[0]!, rows: cells.slice(1) });
  };
  for (const line of String(md ?? '').split('\n')) {
    if (line.startsWith('```')) {
      flushTable();
      flushList();
      if (code) out.push({ type: 'code', text: code.join('\n') });
      code = code ? null : [];
      continue;
    }
    if (code) {
      code.push(line);
      continue;
    }
    if (line.startsWith('|')) {
      flushList();
      table.push(line.trim());
      continue;
    }
    flushTable();
    const li = line.match(/^\s*[-*] (.*)/);
    if (li) {
      (list ??= []).push(markdownInline(li[1]!));
      continue;
    }
    flushList();
    const h = line.match(/^(#{1,4}) (.*)/);
    if (h) out.push({ type: 'heading', level: h[1]!.length + 1, inline: markdownInline(h[2]!) });
    else if (line.trim()) out.push({ type: 'paragraph', inline: markdownInline(line) });
  }
  flushTable();
  flushList();
  if (code) out.push({ type: 'code', text: (code as string[]).join('\n') });
  return out;
}

// ---------------------------------------------------------------- nodes (textContent only)
function inlineNodes(parts: Inline[]): Node[] {
  return parts.map((p): Node => {
    switch (p.type) {
      case 'text':
        return document.createTextNode(p.text);
      case 'bold': {
        const b = el('b');
        b.append(...inlineNodes(p.children));
        return b;
      }
      case 'code':
        return el('code', undefined, p.text);
      case 'wiki':
        return el('span', 'muted', p.text);
      case 'link': {
        if (!p.href) return document.createTextNode(p.text);
        const a = el('a', undefined, p.text);
        a.href = p.href;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        return a;
      }
    }
  });
}

export function markdownNodes(md: string): Node[] {
  return markdownBlocks(md).map((b): Node => {
    switch (b.type) {
      case 'heading': {
        const h = el(`h${Math.min(b.level, 6)}` as 'h2');
        h.append(...inlineNodes(b.inline));
        return h;
      }
      case 'paragraph': {
        const p = el('p');
        p.append(...inlineNodes(b.inline));
        return p;
      }
      case 'list': {
        const ul = el('ul');
        for (const item of b.items) {
          const li = el('li');
          li.append(...inlineNodes(item));
          ul.append(li);
        }
        return ul;
      }
      case 'code':
        return el('pre', undefined, b.text);
      case 'table': {
        const t = el('table');
        const row = (cells: Inline[][], tag: 'th' | 'td'): void => {
          const tr = el('tr');
          for (const c of cells) {
            const cell = el(tag);
            cell.append(...inlineNodes(c));
            tr.append(cell);
          }
          t.append(tr);
        };
        row(b.header, 'th');
        for (const r of b.rows) row(r, 'td');
        return t;
      }
    }
  });
}
