import { engineCardText, type EngineStatusLike } from '../engine-labels.ts';
import { el } from '../dom.ts';
import type { ScreenDef } from '../router.ts';
import { streamApp } from '../streamapp.ts';

/** Home: one card per engine. */
export const homeScreen: ScreenDef = {
  id: 'home',
  title: 'Home',
  mount(root) {
    root.append(el('h1', undefined, 'Home'));
    const cards = el('div', 'cards');
    root.append(cards);

    const render = (engines: EngineStatusLike[]): void => {
      cards.replaceChildren();
      for (const engine of engines) {
        const t = engineCardText(engine);
        const card = el('div', `card ${engine.state}`);
        card.dataset.engine = engine.name;
        card.append(el('h2', undefined, t.title), el('p', 'state', t.label));
        if (t.reason) card.append(el('p', 'muted', t.reason));
        cards.append(card);
      }
      if (engines.length === 0) cards.append(el('p', 'muted', 'No engines have started yet.'));
    };

    render([]);
    if (streamApp) {
      void streamApp.enginesStatus().then(render);
      streamApp.onEnginesStatus(render);
    }
    return { show() {}, hide() {} };
  },
};
