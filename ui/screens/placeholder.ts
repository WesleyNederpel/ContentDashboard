import { el } from '../dom.ts';
import type { ScreenDef, ScreenId } from '../router.ts';

/** A screen that only has its title until its task fills it in. */
export function placeholderScreen(id: ScreenId, title: string): ScreenDef {
  return {
    id,
    title,
    mount(root) {
      root.append(el('h1', undefined, title));
      return { show() {}, hide() {} };
    },
  };
}
