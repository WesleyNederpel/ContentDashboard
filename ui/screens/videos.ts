import { clip, clipMediaUrl, EngineError } from '../api.ts';
import { button, el, externalLink } from '../dom.ts';
import type { EngineStatusLike } from '../engine-labels.ts';
import { createFeedback } from '../feedback.ts';
import type { ScreenDef } from '../router.ts';
import { streamApp } from '../streamapp.ts';
import { obj, str, type Obj } from './activity-model.ts';
import { createPendingGuard, reviewEngineMessage } from './review-model.ts';
import { videoDetail, type Detail } from './videos-detail.ts';
import {
  approveDayBody,
  batchPanel,
  batchToast,
  CAPTION_PLATFORMS,
  dayView,
  filterVideos,
  latestByPost,
  names,
  queueEditBody,
  queueExplain,
  queueRows,
  QUEUE_RULES,
  SHORT,
  statsData,
  videoCard,
  videoList,
  VIDEOS_POLL_MS,
  type ChipView,
  type DayView,
  type QueueRow,
  type StatsData,
  type Video,
} from './videos-model.ts';

const enc = encodeURIComponent;
const errText = (e: unknown): string => (e instanceof Error ? e.message : String(e));
const down = (e: unknown): boolean => e instanceof EngineError && e.status === 0;

/** Videos & Posting: the finished videos with their numbers, and the posting queue with the Trial Reel batch and the morning list. */
export const videosScreen: ScreenDef = {
  id: 'videos',
  title: 'Videos & Posting',
  mount(root) {
    root.append(el('h1', undefined, 'Videos & Posting'));
    const message = el('p', 'videos-message');
    message.hidden = true;
    const main = el('div', 'videos-screen');
    const feedback = createFeedback();
    const { toast, confirm: ask } = feedback;
    root.append(message, main, ...feedback.nodes);

    // ------------------------------------------------------------ layout
    const videosBox = el('section', 'videos-box');
    const toolbar = el('div', 'toolbar');
    const filter = el('input');
    filter.type = 'text';
    filter.placeholder = 'Filter by name or hook';
    filter.setAttribute('aria-label', 'Filter videos');
    toolbar.append(el('h2', undefined, 'Videos'), filter);
    const videosNote = el('p', 'errors');
    videosNote.hidden = true;
    const grid = el('div', 'video-grid');
    const detailBox = el('section', 'videos-box video-detail-box');
    detailBox.hidden = true;
    videosBox.append(toolbar, videosNote, grid);
    const dayBox = el('section', 'videos-box');
    dayBox.hidden = true;
    const queueBox = el('section', 'videos-box');
    main.append(videosBox, detailBox, dayBox, queueBox);

    // ------------------------------------------------------------ state
    const guard = createPendingGuard();
    let engines: EngineStatusLike[] = [];
    let enginesKnown = false;
    let shown = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    let seq = 0;
    let detailSeq = 0;
    let pollError: string | null = null;

    let videos: Video[] = [];
    let videosError: string | null = null;
    let stats: StatsData = { rows: [], links: {} };
    let queue: Obj | null = null;
    let queueError: string | null = null;
    let day: DayView | null = null;
    let dayNote = '';
    let selected: string | null = null;
    let detail: Detail | null = null;
    let batchSkipped: string[] = []; // backlog videos the last "batch on" could not add (no caption in their note)
    let batchNeedsCaption: string[] = []; // backlog videos it added, held until their caption is fixed (Edit)
    let daySelected: Set<string> | null = null; // null = every clip still waiting
    let backlogOpen = false;
    const sigs = { grid: '', queue: '', day: '' };

    const engineMsg = (): string | null => (enginesKnown ? reviewEngineMessage(engines) : null);

    // ------------------------------------------------------------ the video grid
    function thumb(name: string): HTMLElement {
      const box = el('div', 'thumb');
      const img = el('img');
      img.loading = 'lazy';
      img.alt = '';
      img.src = clipMediaUrl('thumb', `${name}.jpg`);
      box.append(img);
      return box;
    }

    function renderGrid(force = false): void {
      const list = filterVideos(videos, filter.value);
      const latest = latestByPost(stats.rows);
      const cards = list.map((v) => videoCard(v, stats, latest));
      const sig = JSON.stringify([cards, selected, videosError]);
      if (!force && sig === sigs.grid) return;
      sigs.grid = sig;
      videosNote.hidden = !videosError;
      videosNote.textContent = videosError ? `Videos: ${videosError}` : '';
      grid.hidden = !!videosError;
      if (videosError) return;
      if (!cards.length) {
        grid.replaceChildren(el('p', 'muted', videos.length ? 'No video matches the filter.' : 'No videos yet: log notes appear here after the first render.'));
        return;
      }
      grid.replaceChildren(
        ...cards.map((c) => {
          const card = el('div', `card${selected === c.name ? ' selected' : ''}`);
          card.tabIndex = 0;
          card.dataset.name = c.name;
          const thumbBox = thumb(c.name);
          if (c.duration) thumbBox.append(el('span', 'dur', c.duration));
          const body = el('div', 'body');
          const chips = el('div', 'chips');
          chips.append(el('span', `chip status-${c.status.replace(/[^a-z0-9_-]/gi, '')}`, c.status));
          if (c.chips.length) for (const ch of c.chips) chips.append(el('span', 'chip', ch.text));
          else chips.append(el('span', 'chip off', 'not posted'));
          body.append(el('div', 'title', c.name), el('div', 'muted', `${c.date} · ${c.type}`), chips);
          if (c.warning) body.append(el('div', 'errors small-text', c.warning));
          card.append(thumbBox, body);
          card.addEventListener('click', () => void openVideo(c.name));
          card.addEventListener('keydown', (k) => {
            if (k.key === 'Enter') void openVideo(c.name);
          });
          return card;
        }),
      );
    }
    filter.addEventListener('input', () => renderGrid());

    // ------------------------------------------------------------ video detail
    function closeDetail(): void {
      detailSeq++;
      detail?.dispose();
      detail = null;
      detailBox.replaceChildren();
      detailBox.hidden = true;
      selected = null;
      renderGrid();
    }

    async function hideVideo(name: string): Promise<void> {
      const key = `hide:${name}`;
      if (!guard.begin(key)) return;
      detail?.setBusy(true);
      try {
        const p = el('p', undefined, 'Remove ');
        p.append(el('b', undefined, name), ' from this list? The video file and its stats stay.');
        if (!(await ask([p], 'Remove'))) return;
        await clip.post(`/api/videos/${enc(name)}/hide`);
        toast(`${name} is off the list`);
        closeDetail();
        await refresh();
      } catch (e) {
        toast(errText(e), true);
      } finally {
        guard.end(key);
        detail?.setBusy(false);
      }
    }

    async function unlinkPost(name: string, platform: string): Promise<void> {
      const key = `unlink:${name}:${platform}`;
      if (!guard.begin(key)) return;
      detail?.setBusy(true);
      try {
        await clip.post('/api/unlink', { video: name, platform });
        toast('Unlinked: it is back under unlinked posts');
        await refresh();
        await openVideo(name, false);
      } catch (e) {
        toast(errText(e), true);
      } finally {
        guard.end(key);
        detail?.setBusy(false);
      }
    }

    async function openVideo(name: string, scroll = true): Promise<void> {
      const mine = ++detailSeq;
      selected = name;
      renderGrid();
      let v: unknown;
      try {
        v = await clip.get<unknown>(`/api/videos/${enc(name)}`);
      } catch (e) {
        if (mine === detailSeq) toast(errText(e), true);
        return;
      }
      if (mine !== detailSeq || !shown) return; // another video was opened, or the screen left
      detail?.dispose();
      detail = videoDetail(obj(v), stats, {
        close: () => closeDetail(),
        hide: () => hideVideo(name),
        unlink: (p) => unlinkPost(name, p),
      });
      detailBox.replaceChildren(detail.node);
      detailBox.hidden = false;
      detail.draw();
      if (scroll) detailBox.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    // ------------------------------------------------------------ queue actions
    /** One request per row (or batch) at a time: the buttons stay disabled until it answers. */
    async function queueRun(key: string, fn: () => Promise<void>): Promise<void> {
      if (!guard.begin(key)) return;
      renderQueue(true);
      try {
        await fn();
      } catch (e) {
        toast(errText(e), true);
      } finally {
        guard.end(key);
      }
      await refresh();
    }

    async function batchAction(on: boolean): Promise<void> {
      await queueRun('batch', async () => {
        if (!on && !(await ask([el('p', undefined, 'Switch the Trial Reel batch off? The videos left wait until you switch it on again.')], 'Switch off'))) return;
        const r = obj(await clip.post<unknown>('/api/queue/trial-batch', { on }));
        batchSkipped = on ? names(r.skipped) : [];
        batchNeedsCaption = on ? names(r.needs_caption) : [];
        if (on) toast(batchToast(r));
      });
    }

    function labelled(text: string, control: HTMLElement): HTMLElement {
      const l = el('label', 'field', text);
      l.append(control);
      return l;
    }
    const area = (rows: number, value: string): HTMLTextAreaElement => Object.assign(el('textarea'), { rows, value });
    const field = (value: string): HTMLInputElement => Object.assign(el('input'), { type: 'text', value });

    async function editEntry(name: string, e: Obj): Promise<void> {
      await queueRun(`row:${name}`, async () => {
        const own = obj(e.captions);
        const caption = area(3, str(e.caption));
        const per = Object.fromEntries(CAPTION_PLATFORMS.map((p) => [p, area(2, str(own[p]))]));
        const title = field(str(e.title));
        const game = field(str(e.game));
        const ok = await ask(
          [
            el('h3', undefined, `Edit ${name}`),
            labelled('Caption', caption),
            ...CAPTION_PLATFORMS.map((p) => labelled(`${SHORT[p]} caption (empty = the caption above)`, per[p]!)),
            labelled('YouTube title', title),
            labelled('Game', game),
          ],
          'Save',
        );
        if (!ok) return;
        const captions = Object.fromEntries(CAPTION_PLATFORMS.map((p) => [p, per[p]!.value]));
        await clip.post('/api/queue/edit', queueEditBody(name, { caption: caption.value, captions, title: title.value, game: game.value }));
      });
    }

    async function rowAction(act: 'copy' | 'add' | 'remove' | 'retry' | 'edit', name: string, e: Obj, platform = ''): Promise<void> {
      if (act === 'edit') return editEntry(name, e);
      if (act === 'copy') {
        try {
          await navigator.clipboard.writeText(str(obj(e.captions).tiktok) || str(e.caption));
          toast('TikTok caption copied');
        } catch (err) {
          toast(errText(err), true);
        }
        return;
      }
      await queueRun(`row:${name}`, async () => {
        if (act === 'add') {
          const r = obj(await clip.post<unknown>('/api/queue/add', { name }));
          toast(`${name} queued for ${str(r.when)}`);
        } else if (act === 'remove') {
          const p = el('p', undefined, 'Take ');
          p.append(el('b', undefined, name), ' out of the posting queue? The video stays in output/.');
          if (!(await ask([p], 'Remove'))) return;
          await clip.post('/api/queue/remove', { name });
        } else await clip.post('/api/queue/retry', { name, platform });
      });
    }

    // ------------------------------------------------------------ queue
    function chipNodes(c: ChipView): Node[] {
      const chip = el('span', `chip ${c.cls}`, c.text);
      if (c.title) chip.title = c.title;
      const out: Node[] = [chip];
      if (c.href) out.push(document.createTextNode(' '), externalLink('open', c.href));
      if (c.extra) out.push(document.createTextNode(' '), el('span', `chip ${c.extra.cls}`, c.extra.text));
      return out;
    }

    function rowNode(r: QueueRow, e: Obj): HTMLElement {
      const li = el('li');
      li.dataset.name = r.name;
      const name = el('div', 'name');
      name.append(el('b', undefined, r.title), ` · ${r.name}`);
      const cap = el('div', 'queue-caption small-text', r.caption);
      if (r.checkCaption) cap.append(' ', el('span', 'chip bad', 'check caption'));
      name.append(cap);
      for (const c of r.ownCaptions) name.append(el('div', 'queue-caption small-text muted', c));
      for (const c of r.errors) name.append(el('div', 'errors small-text', c));
      if (r.wait) name.append(el('div', 'muted small-text', r.wait));
      const chips = el('div', 'chips');
      if (r.waitChip) chips.append(el('span', `chip ${r.waitChip.bad ? 'bad' : 'busy'}`, r.waitChip.text), ' ');
      for (const c of r.chips) chips.append(...chipNodes(c), ' ');
      const actions = el('div', 'actions');
      const busy = guard.keys.has(`row:${r.name}`);
      const add = (label: string, cls: string, fn: () => void): void => {
        const b = button(label, fn);
        if (cls) b.className = cls;
        b.disabled = busy;
        actions.append(b);
      };
      add('Copy caption', '', () => void rowAction('copy', r.name, e));
      if (r.actions.edit) add('Edit', '', () => void rowAction('edit', r.name, e));
      if (r.actions.remove) add('Remove', 'danger', () => void rowAction('remove', r.name, e));
      for (const t of r.actions.retry) add(t.label, 'primary', () => void rowAction('retry', r.name, e, t.platform));
      li.append(name, chips, actions);
      return li;
    }

    function renderQueue(force = false): void {
      const sig = JSON.stringify([queue, queueError, batchSkipped, batchNeedsCaption, [...guard.keys]]);
      if (!force && sig === sigs.queue) return;
      sigs.queue = sig;
      queueBox.replaceChildren(el('h3', undefined, 'Posting queue'));
      if (queueError || !queue) {
        queueBox.append(el('p', 'errors', `Posting queue: ${queueError ?? 'not loaded yet'}`));
        return;
      }
      const q = queue;
      const tb = obj(q.trial_batch); // an older server sends no trial_batch
      const slots = names(q.slots);
      const bp = obj(q.browser_posting);
      if (bp.on) {
        const p = el('p', 'small-text');
        p.append(el('span', 'chip busy', 'Claude posts in the browser'), ' ');
        const pd = obj(q.per_day);
        if (q.per_day) {
          p.append('Today: ', el('b', undefined, str(pd.n)), ` (${str(pd.why)})`);
        } else if (q.per_day_error) p.append(el('span', 'errors', str(q.per_day_error)));
        queueBox.append(p);
      }

      const panel = batchPanel(tb, batchSkipped, batchNeedsCaption);
      const batch = el('div', 'queue-batch');
      const label = el('label');
      const box = el('input');
      box.type = 'checkbox';
      box.checked = panel.on;
      box.disabled = guard.keys.has('batch');
      box.addEventListener('change', () => void batchAction(box.checked));
      label.append(box, ' ', el('b', undefined, 'Trial Reel batch'));
      batch.append(label, ' ', el('span', 'muted small-text', panel.note));
      for (const row of panel.rows) {
        const d = el('div');
        d.append(el('span', row.kind === 'paused' ? 'chip bad' : row.kind === 'next' ? 'small-text' : 'small-text muted', row.text));
        if (row.kind === 'paused') {
          const b = button('Resume', () => void batchAction(true));
          b.className = 'primary';
          b.disabled = guard.keys.has('batch');
          d.append(' ', b);
        }
        batch.append(d);
      }
      queueBox.append(batch, el('p', 'muted small-text', `${queueExplain({ slots, browser_posting: { on: !!bp.on } })} ${QUEUE_RULES}`));

      const rows = queueRows(q, tb);
      const entries = new Map(Array.isArray(q.entries) ? q.entries.map((x) => [str(obj(x).name), obj(x)] as const) : []);
      if (rows.length) {
        const ul = el('ul', 'list queue-list');
        for (const r of rows) ul.append(rowNode(r, entries.get(r.name) ?? {}));
        queueBox.append(ul);
      } else queueBox.append(el('p', 'muted', 'Nothing queued: approved videos join the queue by themselves.'));

      const backlog = names(q.backlog);
      if (backlog.length) {
        const d = el('details', 'queue-backlog');
        d.open = backlogOpen;
        d.addEventListener('toggle', () => (backlogOpen = d.open));
        const ul = el('ul', 'list');
        for (const n of backlog) {
          const li = el('li');
          const add = button('Add to queue', () => void rowAction('add', n, {}));
          add.disabled = guard.keys.has(`row:${n}`);
          const act = el('span', 'actions');
          act.append(add);
          li.append(el('span', 'name', n), ' ', act);
          ul.append(li);
        }
        d.append(el('summary', undefined, `Older videos not posted yet (${backlog.length})`), ul);
        queueBox.append(d);
      }
    }

    // ------------------------------------------------------------ the morning list
    async function approveDay(d: DayView, picked: string[]): Promise<void> {
      if (!guard.begin('day')) return;
      renderDay(true);
      try {
        const p = el('p', undefined, `Approve ${picked.length} clip(s) of ${d.date}? They are marked due at their slots. A Claude session with Chrome (the Clip Poster) publishes each one at its slot; with no such session open the posts wait. A clip you leave out moves to the next day's list.`);
        if (!(await ask([p], 'Approve'))) return;
        const r = obj(await clip.post<unknown>('/api/posting/day/approve', approveDayBody(d.date, picked)));
        toast(`Approved ${Array.isArray(r.clips) ? r.clips.length : picked.length} clip(s) for ${d.date}`);
        daySelected = null;
      } catch (e) {
        toast(errText(e), true); // e.g. 409: today's list was answered already
      } finally {
        guard.end('day');
      }
      await refresh();
    }

    function renderDay(force = false): void {
      const sig = JSON.stringify([day, dayNote, daySelected && [...daySelected], guard.keys.has('day')]);
      if (!force && sig === sigs.day) return;
      sigs.day = sig;
      dayBox.hidden = !day && !dayNote;
      if (!day) return dayBox.replaceChildren(el('h3', undefined, "Today's posting list"), el('p', 'muted small-text', dayNote));
      const d = day;
      const busy = guard.keys.has('day');
      const head = el('p', 'small-text', `${d.date}${d.n !== null ? ` · ${d.n} clip(s) today` : ''}${d.why ? ` (${d.why})` : ''}`);
      const kids: Node[] = [el('h3', undefined, "Today's posting list"), head];
      const picked = (): string[] => d.pending.filter((n) => (daySelected ? daySelected.has(n) : true));
      let approveBtn: HTMLButtonElement | null = null;
      if (d.clips.length) {
        const ul = el('ul', 'list day-list');
        for (const c of d.clips) {
          const li = el('li');
          const name = el('div', 'name');
          const row = el('div');
          if (!c.approved) {
            const box = el('input');
            box.type = 'checkbox';
            box.checked = daySelected ? daySelected.has(c.name) : true;
            box.disabled = busy;
            box.setAttribute('aria-label', `Approve ${c.name}`);
            box.addEventListener('change', () => {
              daySelected = new Set(d.pending.filter((n) => (n === c.name ? box.checked : daySelected ? daySelected.has(n) : true)));
              sigs.day = JSON.stringify([day, dayNote, [...daySelected], guard.keys.has('day')]); // this rebuild is not needed: the box already shows it
              if (approveBtn) approveBtn.textContent = `Approve ${picked().length} clip(s)`;
            });
            row.append(box, ' ');
          }
          row.append(el('b', undefined, c.slot), ` · ${c.name} · ${c.platforms || '-'} `, el('span', c.approved ? 'chip status-done' : 'chip off', c.approved ? 'approved' : 'waiting'));
          name.append(row, el('div', 'queue-caption small-text', c.caption));
          li.append(name);
          ul.append(li);
        }
        kids.push(ul);
      } else kids.push(el('p', 'muted', 'Nothing on the list today.'));
      for (const l of d.leftOut) kids.push(el('p', 'muted small-text', `Left out: ${l}`));
      for (const l of d.due) kids.push(el('p', 'small-text', `Due now: ${l}`));
      if (d.pending.length) {
        approveBtn = button(`Approve ${picked().length} clip(s)`, () => {
          const chosen = picked();
          if (!chosen.length) return toast('Tick at least one clip first', true);
          void approveDay(d, chosen);
        });
        approveBtn.className = 'primary';
        approveBtn.disabled = busy;
        kids.push(approveBtn);
      }
      dayBox.replaceChildren(...kids);
    }

    // ------------------------------------------------------------ render and poll
    function render(): void {
      const msg = engineMsg() ?? pollError;
      message.hidden = !msg;
      message.textContent = msg ?? '';
      main.hidden = !!msg;
      if (msg) return;
      renderGrid();
      renderDay();
      renderQueue();
    }

    async function refresh(): Promise<void> {
      if (!shown) return;
      if (engineMsg()) return render(); // the engine is down: no request, no spinner
      const mine = ++seq;
      const [v, s, q] = await Promise.allSettled([clip.get<unknown>('/api/videos'), clip.get<unknown>('/api/stats'), clip.get<unknown>('/api/queue')]);
      if (mine !== seq) return; // a newer refresh started meanwhile
      const failures = [v, s, q].filter((r): r is PromiseRejectedResult => r.status === 'rejected');
      if (failures.length === 3 && failures.every((f) => down(f.reason))) {
        pollError = 'The clip engine is not running.';
        return render();
      }
      pollError = null;
      if (v.status === 'fulfilled') {
        videos = videoList(v.value);
        videosError = null;
      } else videosError = errText(v.reason);
      if (s.status === 'fulfilled') stats = statsData(s.value);
      if (q.status === 'fulfilled') {
        queue = obj(q.value);
        queueError = null;
      } else queueError = errText(q.reason);
      day = null;
      dayNote = '';
      if (queue && obj(queue.browser_posting).on) {
        try {
          day = dayView(await clip.get<unknown>('/api/posting/day'));
        } catch (e) {
          dayNote = errText(e); // e.g. no stream day set yet
        }
        if (mine !== seq) return;
      }
      if (s.status === 'fulfilled' && detail) detail.update(stats); // the open video's numbers follow the poll; its player stays
      render();
    }

    const onEngines = (list: EngineStatusLike[]): void => {
      engines = list;
      enginesKnown = true;
      pollError = null;
      render();
      if (shown) void refresh(); // the engine came or went: reload now
    };

    if (streamApp) {
      void streamApp.enginesStatus().then(onEngines).catch(() => {});
      streamApp.onEnginesStatus(onEngines);
    }

    return {
      show() {
        shown = true;
        void refresh();
        timer = setInterval(() => void refresh(), VIDEOS_POLL_MS);
      },
      hide() {
        shown = false;
        if (timer) clearInterval(timer);
        timer = undefined;
        seq++; // drop an answer still on its way
        detailSeq++;
        for (const v of detailBox.querySelectorAll('video')) v.pause(); // do not play on behind another screen
      },
    };
  },
};
