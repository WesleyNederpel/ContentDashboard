import type { CreditsPayload } from '../../src/domain/snapshot.ts';
import type { PlayFailure } from '../../src/server/play.ts';
import type { SessionSummary } from '../../src/domain/summary.ts';
import { getJson, sendJson, UNREACHABLE } from './api.ts';
import { el } from './form.ts';
import { playMessage } from './model.ts';
import { mountPreview } from './preview.ts';

/**
 * The Test tab: a preview with the saved settings and test data, fresh test data, and playing
 * the test credits in OBS. The disabled button is only a convenience: the server refuses test
 * play on its own while a real session is open.
 */
export function showTest(root: HTMLElement, token: number, current: () => number): void {
  const live = (): boolean => token === current();

  const previewBox = el('div');
  const preview = mountPreview(previewBox);
  const previewError = el('p', 'error');
  previewError.hidden = true;
  const replay = el('button', 'button secondary', 'Replay');
  replay.type = 'button';
  const fresh = el('button', 'button secondary', 'New test data');
  fresh.type = 'button';
  const playBtn = el('button', 'button', 'Play in OBS');
  playBtn.type = 'button';
  const blocked = el('p', 'muted', 'Disabled during a stream.');
  blocked.hidden = true;
  const hint = el('p', 'muted', 'Only works while the Ending scene is live in Program and OBS is not streaming.');
  const result = el('p');
  result.hidden = true;

  let lastPayload: CreditsPayload | null = null;
  let requestId = 0;

  function showPreviewError(message: string): void {
    previewError.textContent = message;
    previewError.hidden = false;
  }

  async function refresh(): Promise<void> {
    const my = ++requestId;
    try {
      const res = await sendJson<unknown>('POST', '/api/preview', {});
      if (my !== requestId || !live()) return;
      if (res.status === 200) {
        previewError.hidden = true;
        lastPayload = res.data as CreditsPayload;
        preview.play(lastPayload);
      } else {
        const data = res.data as { error?: string } | null;
        showPreviewError(data?.error ?? 'The preview could not be loaded.');
      }
    } catch (e) {
      if (my !== requestId || !live()) return;
      showPreviewError(e instanceof Error ? e.message : UNREACHABLE);
    }
  }

  async function checkSession(): Promise<void> {
    try {
      const s = await getJson<{ session: SessionSummary | null }>('/api/status');
      if (!live()) return;
      playBtn.disabled = s.session !== null;
      blocked.hidden = s.session === null;
    } catch {
      // unknown state: leave the button as it is; the server decides on play
    }
  }

  replay.addEventListener('click', () => {
    if (lastPayload) preview.play(lastPayload);
    else void refresh();
  });

  fresh.addEventListener('click', () => {
    fresh.disabled = true;
    void (async () => {
      try {
        const res = await sendJson<unknown>('POST', '/api/test/data', {});
        if (!live()) return;
        if (res.status === 201) await refresh();
        else showPreviewError('Creating new test data failed.');
      } catch (e) {
        if (live()) showPreviewError(e instanceof Error ? e.message : UNREACHABLE);
      } finally {
        fresh.disabled = false;
      }
    })();
  });

  playBtn.addEventListener('click', () => {
    playBtn.disabled = true;
    result.hidden = true;
    void (async () => {
      let ok = false;
      try {
        const res = await sendJson<{ ok?: boolean; reason?: PlayFailure; message?: string }>('POST', '/api/test/play', {});
        if (!live()) return;
        ok = res.status === 200 && res.data?.ok === true;
        result.textContent = playMessage({ ok, reason: res.data?.reason, message: res.data?.message });
        result.className = ok ? 'muted' : 'error';
      } catch (e) {
        if (!live()) return;
        result.textContent = e instanceof Error ? e.message : UNREACHABLE;
        result.className = 'error';
      }
      result.hidden = false;
      playBtn.disabled = false;
      await checkSession();
    })();
  });

  root.replaceChildren(
    el('h2', undefined, 'Test'),
    el('p', 'muted', 'The preview uses your saved settings with test data. Test data never ends up in your real credits.'),
    previewBox,
    previewError,
    replay,
    fresh,
    playBtn,
    blocked,
    hint,
    result,
  );
  void refresh();
  void checkSession();
}
