import { showCredits } from './credits-tab.ts';
import { showData } from './data-tab.ts';
import { el } from './form.ts';
import { showGoals } from './goals-tab.ts';
import { TABS, TAB_LABELS, tabFromHash, type TabId } from './model.ts';
import { showStatus } from './status-tab.ts';
import { showStyle } from './style-tab.ts';
import { showTest } from './test-tab.ts';

const tabsEl = document.getElementById('tabs')!;
const view = document.getElementById('view')!;
let generation = 0;

function renderTabs(active: TabId): void {
  tabsEl.replaceChildren(
    ...TABS.map((id) => {
      const a = el('a', undefined, TAB_LABELS[id]);
      a.href = `#${id}`;
      if (id === active) a.setAttribute('aria-current', 'page');
      return a;
    }),
  );
}

function connectLink(label: string, authPath: string): HTMLElement {
  const a = el('a', 'button', label);
  a.href = authPath;
  a.target = '_blank';
  a.rel = 'noopener';
  return a;
}

function route(): void {
  const id = tabFromHash(location.hash);
  renderTabs(id);
  const token = ++generation; // the previous tab's polling and in-flight requests stop
  const current = (): number => generation;
  if (id === 'status') showStatus(view, token, current, connectLink);
  else if (id === 'credits') showCredits(view, token, current);
  else if (id === 'vormgeving') showStyle(view, token, current);
  else if (id === 'doelen') showGoals(view, token, current);
  else if (id === 'gegevens') showData(view, token, current);
  else showTest(view, token, current);
}

window.addEventListener('hashchange', route);
route();
