import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderCredits, safeAccent, safeWidthPct, safeSide, safeOpacity, safeGap } from '../../web/overlay/render.ts';

test('safeAccent accepts hex colours only', () => {
  assert.equal(safeAccent('#abc'), '#abc');
  assert.equal(safeAccent('#F2711C'), '#F2711C');
  assert.equal(safeAccent('red; background:url(x)'), '#F2711C');
  assert.equal(safeAccent(undefined), '#F2711C');
});

test('safeWidthPct falls back to 38 outside 10..100', () => {
  assert.equal(safeWidthPct(50), 50);
  assert.equal(safeWidthPct(5), 38);
  assert.equal(safeWidthPct(Number.NaN), 38);
  assert.equal(safeWidthPct('50'), 38);
});

test('safeSide, safeOpacity and safeGap fall back outside their ranges', () => {
  assert.equal(safeSide('left'), 'left');
  assert.equal(safeSide('right'), 'right');
  assert.equal(safeSide('middle'), 'right');
  assert.equal(safeSide(undefined), 'right');
  assert.equal(safeOpacity(0), 0);
  assert.equal(safeOpacity(1), 1);
  assert.equal(safeOpacity(0.4), 0.4);
  assert.equal(safeOpacity(1.5), 0.78);
  assert.equal(safeOpacity(-0.1), 0.78);
  assert.equal(safeOpacity(Number.NaN), 0.78);
  assert.equal(safeOpacity('0.5'), 0.78);
  assert.equal(safeGap(40), 40);
  assert.equal(safeGap(300), 300);
  assert.equal(safeGap(39), 120);
  assert.equal(safeGap(301), 120);
  assert.equal(safeGap(Number.NaN), 120);
  assert.equal(safeGap('100'), 120);
});

interface FakeNode {
  tag: string;
  className: string;
  textContent: string;
  children: FakeNode[];
  append(...n: FakeNode[]): void;
  replaceChildren(...n: FakeNode[]): void;
}
function fakeDoc() {
  const doc: { createElement(tag: string): FakeNode; documentElement: unknown } = {
    createElement(tag) {
      const n: FakeNode = {
        tag,
        className: '',
        textContent: '',
        children: [],
        append(...c) {
          n.children.push(...c);
        },
        replaceChildren(...c) {
          n.children = c;
        },
      };
      return n;
    },
    documentElement: { style: { setProperty() {} }, classList: { toggle() {} } },
  };
  return doc;
}

test('a row with an empty detail renders no detail span', () => {
  const doc = fakeDoc();
  const column = doc.createElement('div');
  (column as unknown as { ownerDocument: unknown }).ownerDocument = doc;
  renderCredits(
    {
      sessionId: 1,
      generatedAt: '',
      isTest: false,
      sections: [
        {
          key: 'followers',
          title: 'NIEUWE VOLGERS',
          rows: [
            { name: 'Anna', detail: '' },
            { rank: 1, name: 'Bo', detail: '5 berichten' },
          ],
        },
      ],
      style: { accent: '#fff', speedPxPerSec: 10, widthPct: 20, side: 'right', backdropOpacity: 0.5, sectionGapPx: 100 },
    },
    column as unknown as HTMLElement,
  );
  const [, empty, full] = column.children[0]!.children;
  assert.deepEqual(empty!.children.map((c) => c.className), ['name']);
  assert.deepEqual(full!.children.map((c) => c.className), ['rank', 'name', 'detail']);
});
