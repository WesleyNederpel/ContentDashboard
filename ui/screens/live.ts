import { engineCardText, type EngineStatusLike } from '../engine-labels.ts';
import { el } from '../dom.ts';
import type { ScreenDef } from '../router.ts';
import { streamApp } from '../streamapp.ts';

const PANEL_URL = 'http://127.0.0.1:4790/paneel';

/** Live: the live engine's own panel in a frame, until it gets native screens. */
export const liveScreen: ScreenDef = {
  id: 'live',
  title: 'Live',
  mount(root) {
    root.append(el('h1', undefined, 'Live'));
    const message = el('p', 'muted live-message');
    const frame = el('iframe', 'live-frame');
    frame.title = 'Live panel';
    frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox');
    frame.hidden = true;
    root.append(message, frame);

    const render = (engines: EngineStatusLike[]): void => {
      const liveEngine = engines.find((e) => e.name === 'live');
      const running = liveEngine?.state === 'running';
      if (running) {
        // Set src only once so a status update does not reload the panel.
        if (frame.getAttribute('src') !== PANEL_URL) frame.src = PANEL_URL;
      } else {
        frame.removeAttribute('src');
      }
      frame.hidden = !running;
      message.hidden = running;
      message.textContent = liveEngine
        ? `The live engine is not running (${engineCardText(liveEngine).label.toLowerCase()}). The panel appears here when it is.`
        : 'Waiting for engine status.';
    };

    render([]);
    if (streamApp) {
      void streamApp.enginesStatus().then(render);
      streamApp.onEnginesStatus(render);
    }
    return { show() {}, hide() {} };
  },
};
