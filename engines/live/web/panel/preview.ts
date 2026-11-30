import type { CreditsPayload } from '../../src/domain/snapshot.ts';
import { OVERLAY_HEIGHT, OVERLAY_WIDTH, previewScale } from './model.ts';
import { el } from './form.ts';

/**
 * A 1920x1080 overlay iframe scaled to the container width, over a dark stand-in webcam image.
 * The container height follows the scale so the page layout does not jump.
 */
export function mountPreview(container: HTMLElement): { play(payload: CreditsPayload): void; destroy(): void } {
  const stage = el('div', 'preview-stage');
  stage.style.width = `${OVERLAY_WIDTH}px`;
  stage.style.height = `${OVERLAY_HEIGHT}px`;
  stage.append(el('span', 'preview-cam', 'webcam'));

  const frame = el('iframe', 'preview-frame');
  frame.src = '/overlay?preview=1';
  frame.title = 'Voorbeeld van de credits';
  frame.tabIndex = -1;
  frame.width = String(OVERLAY_WIDTH);
  frame.height = String(OVERLAY_HEIGHT);
  stage.append(frame);
  container.classList.add('preview');
  container.replaceChildren(stage);

  // The container is attached after mountPreview returns, so measure through a ResizeObserver
  // (fires on attach and on every width change, window resizes included).
  const fit = (): void => {
    const scale = previewScale(container.clientWidth);
    stage.style.transform = `scale(${scale})`;
    container.style.height = `${OVERLAY_HEIGHT * scale}px`;
  };
  const observer = new ResizeObserver(() => {
    if (!container.isConnected) observer.disconnect();
    else fit();
  });
  observer.observe(container);
  fit();

  let loaded = false;
  let pending: CreditsPayload | null = null;
  const post = (payload: CreditsPayload): void => {
    frame.contentWindow?.postMessage({ type: 'previewPlay', payload }, location.origin);
  };
  frame.addEventListener('load', () => {
    loaded = true;
    if (pending) post(pending);
    pending = null;
  });

  return {
    play(payload) {
      if (loaded) post(payload);
      else pending = payload;
    },
    destroy() {
      observer.disconnect();
    },
  };
}
