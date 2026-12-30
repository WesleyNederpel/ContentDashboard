import { setTransport } from '../../engines/live/web/panel/api.ts';
import { showCredits } from '../../engines/live/web/panel/credits-tab.ts';
import { showData } from '../../engines/live/web/panel/data-tab.ts';
import { showGoals } from '../../engines/live/web/panel/goals-tab.ts';
import { TABS, TAB_LABELS, type TabId } from '../../engines/live/web/panel/model.ts';
import { showStatus, type ConnectButton } from '../../engines/live/web/panel/status-tab.ts';
import { showStyle } from '../../engines/live/web/panel/style-tab.ts';
import { showTest } from '../../engines/live/web/panel/test-tab.ts';
import { clip, liveFetch } from '../api.ts';
import { button, el } from '../dom.ts';
import type { EngineStatusLike } from '../engine-labels.ts';
import type { ScreenDef } from '../router.ts';
import { streamApp } from '../streamapp.ts';
import { LIVE_BASE, liveEngineMessage, liveOffText, obsUrls } from './live-model.ts';

/** Login buttons open the engine's own auth page; the shell hands those URLs to the system browser. */
const connectButton: ConnectButton = (label, authPath) => {
  const b = button(label, () => void window.open(`${LIVE_BASE}${authPath}`, '_blank', 'noopener'));
  b.className = 'button';
  return b;
};

function obsRow(label: string, url: string): HTMLElement {
  const row = el('div', 'row');
  const left = el('div');
  left.append(el('div', 'name', label), el('div', 'detail', url));
  const right = el('div', 'value');
  const state = el('span', 'muted');
  const copy = button('Copy', () => {
    void navigator.clipboard.writeText(url).then(
      () => {
        state.textContent = 'Copied';
        setTimeout(() => (state.textContent = ''), 2000);
      },
      () => {
        state.textContent = 'Copy failed';
      },
    );
  });
  copy.className = 'button';
  right.append(state, copy);
  row.append(left, right);
  return row;
}

/** Live: the live engine's panel (status, credits, style, data, test) as native sub-tabs. */
export const liveScreen: ScreenDef = {
  id: 'live',
  title: 'Live',
  mount(root) {
    // The panel modules talk to the engine through the app's IPC proxy.
    setTransport({ fetch: liveFetch, base: LIVE_BASE });

    root.append(el('h1', undefined, 'Live'));
    const message = el('p', 'muted live-message');
    const body = el('div', 'live-screen');
    body.hidden = true;
    root.append(message, body);

    const obs = el('div', 'rows live-obs');
    obs.append(...obsUrls().map((u) => obsRow(u.label, u.url)));
    const tabs = el('nav', 'live-tabs');
    tabs.setAttribute('aria-label', 'Live panel');
    const view = el('div', 'live-view');
    body.append(el('h2', undefined, 'OBS browser sources'), obs, tabs, view);

    let shown = false;
    let running = false;
    let tab: TabId = 'status';
    let generation = 0; // bumping it stops the current tab's polling and in-flight updates

    const markTab = (): void => {
      for (const b of tabs.children) b.setAttribute('aria-current', b.getAttribute('data-tab') === tab ? 'page' : 'false');
    };

    const renderTab = (): void => {
      const token = ++generation;
      const current = (): number => generation;
      markTab();
      if (tab === 'status') showStatus(view, token, current, connectButton);
      else if (tab === 'credits') showCredits(view, token, current);
      else if (tab === 'vormgeving') showStyle(view, token, current);
      else if (tab === 'doelen') showGoals(view, token, current);
      else if (tab === 'gegevens') showData(view, token, current);
      else showTest(view, token, current);
    };

    for (const id of TABS) {
      const b = button(TAB_LABELS[id], () => {
        tab = id;
        if (running && shown) renderTab();
        else markTab();
      });
      b.setAttribute('data-tab', id);
      tabs.append(b);
    }
    markTab();

    let offText: string | null = null;
    let lastEngines: EngineStatusLike[] = [];
    // Switched off on purpose (streams off on this PC): say where Live runs instead.
    const lookupOff = async (engines: EngineStatusLike[]): Promise<void> => {
      const l = engines.find((e) => e.name === 'live');
      if (!streamApp || l?.state !== 'off' || !l.reason?.startsWith('streams is off')) {
        offText = null;
        return;
      }
      let streamer = '';
      let thisPc = '';
      try {
        if (engines.find((e) => e.name === 'clip')?.state === 'running') {
          const s = await clip.get<{ this_pc?: string; streams?: { streamer?: string } }>('/api/settings');
          streamer = s.streams?.streamer ?? '';
          thisPc = s.this_pc ?? '';
        }
      } catch {
        // fall back to the plain text
      }
      offText = liveOffText(false, streamer, thisPc);
      if (lastEngines === engines) onEngines(engines, true);
    };

    const onEngines = (engines: EngineStatusLike[], fromLookup = false): void => {
      lastEngines = engines;
      if (!fromLookup) void lookupOff(engines);
      const l = engines.find((e) => e.name === 'live');
      const text = l?.state === 'off' && offText ? offText : liveEngineMessage(engines);
      const wasRunning = running;
      running = text === null;
      message.hidden = running;
      message.textContent = text ?? '';
      body.hidden = !running;
      if (!running) {
        ++generation; // nothing polls an engine that is down
        view.replaceChildren();
      } else if (!wasRunning && shown) renderTab();
    };

    onEngines([]);
    if (streamApp) {
      void streamApp.enginesStatus().then(onEngines).catch(() => {});
      streamApp.onEnginesStatus(onEngines);
    }

    return {
      show() {
        shown = true;
        if (running) renderTab();
      },
      hide() {
        shown = false;
        ++generation;
      },
    };
  },
};
