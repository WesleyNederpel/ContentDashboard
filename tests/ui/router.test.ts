import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRouter } from '../../ui/router.ts';

function node() {
  const n: any = {
    children: [] as any[],
    hidden: false,
    className: '',
    textContent: '',
    attrs: {} as Record<string, string>,
    handlers: {} as Record<string, () => void>,
    classList: { toggle(c: string, on: boolean) { n.cls = on ? c : ''; } },
    append(...c: any[]) { n.children.push(...c); },
    setAttribute(k: string, v: string) { n.attrs[k] = v; },
    addEventListener(t: string, h: () => void) { n.handlers[t] = h; },
  };
  return n;
}

test('show hides the old screen and shows the new one, once each', () => {
  const doc = { createElement: () => node() };
  (globalThis as any).document = doc;
  const log: string[] = [];
  const mk = (id: string) => ({ id: id as any, title: id, mount: () => ({ show: () => log.push(`${id}:show`), hide: () => log.push(`${id}:hide`) }) });
  const r = createRouter(node(), node(), [mk('home'), mk('review')]);
  assert.deepEqual(log, ['home:show']);
  log.length = 0;
  r.show('review');
  assert.deepEqual(log, ['home:hide', 'review:show']);
  log.length = 0;
  r.show('review');
  assert.deepEqual(log, []);
  delete (globalThis as any).document;
});
