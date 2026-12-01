import { clip, clipMediaUrl, EngineError } from '../api.ts';
import { button, el } from '../dom.ts';
import type { EngineStatusLike } from '../engine-labels.ts';
import type { ScreenDef } from '../router.ts';
import { streamApp } from '../streamapp.ts';
import {
  approveText,
  cardSignature,
  createPendingGuard,
  FB_MODE,
  failedText,
  isFailed,
  metaLine,
  pairState,
  postCaption,
  previewName,
  reviewActionState,
  reviewEngineMessage,
  reviewItems,
  type FbMode,
  type ReviewAction,
  type ReviewItem,
  type SideView,
} from './review-model.ts';

const POLL_MS = 10_000;
const RELEASE_MS = 400;

type ActionResult = { approve?: { error?: string; note?: string }; message?: string } | null;

/** Review: the previews waiting for approval, as cards; Approve, Reject, Feedback, and Pick for A/B pairs. */
export const reviewScreen: ScreenDef = {
  id: 'review',
  title: 'Review',
  mount(root) {
    root.append(el('h1', undefined, 'Review'));
    const message = el('p', 'review-message');
    message.hidden = true;
    const empty = el('p', 'muted review-empty', 'Nothing to review.');
    empty.hidden = true;
    const list = el('div', 'review-cards');
    const toasts = el('div', 'review-toasts');
    toasts.setAttribute('role', 'status');
    const dialog = el('dialog', 'review-dialog');
    const dialogBody = el('div');
    const dialogCancel = button('Cancel', () => {});
    dialogCancel.value = 'cancel';
    dialogCancel.type = 'submit';
    const dialogOk = button('OK', () => {});
    dialogOk.value = 'ok';
    dialogOk.type = 'submit';
    dialogOk.className = 'primary';
    const form = el('form');
    form.method = 'dialog';
    const dialogButtons = el('div', 'dialog-buttons');
    dialogButtons.append(dialogCancel, dialogOk);
    form.append(dialogBody, dialogButtons);
    dialog.append(form);
    root.append(message, empty, list, toasts, dialog);

    // Per card, kept across the poll so half-typed feedback and a playing video survive.
    const drafts = new Map<string, string>();
    const whys = new Map<string, string>();
    const modes = new Map<string, FbMode>();
    const open = new Set<string>();
    const guard = createPendingGuard();
    const pending = guard.keys;
    const nodes = new Map<string, { sig: string; node: HTMLElement }>();

    let items: ReviewItem[] = [];
    let engines: EngineStatusLike[] = [];
    let pollError: string | null = null;
    let shown = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    let seq = 0;

    function toast(text: string, err = false): void {
      const t = el('div', err ? 'err' : undefined, text);
      toasts.append(t);
      setTimeout(() => t.remove(), err ? 9000 : 4000);
    }

    async function ask(paras: Node[], okLabel: string): Promise<boolean> {
      dialogBody.replaceChildren(...paras);
      dialogOk.textContent = okLabel;
      dialog.returnValue = ''; // else an Esc after an earlier OK would confirm this one
      dialog.showModal();
      return new Promise((resolve) => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'ok'), { once: true }));
    }

    const paragraphs = (texts: string[]): HTMLElement[] => texts.map((t) => el('p', undefined, t));

    function applyDisabled(card: HTMLElement, key: string): void {
      const { disabled } = reviewActionState(pending, key);
      for (const b of card.querySelectorAll('button')) b.disabled = disabled;
    }

    /** First click wins: the card's buttons stay disabled until the request answers (Review Focus 3). */
    function begin(card: HTMLElement, key: string): boolean {
      if (!guard.begin(key)) return false;
      applyDisabled(card, key);
      return true;
    }
    function cancel(card: HTMLElement, key: string): void {
      guard.end(key);
      applyDisabled(card, key);
    }

    // An open <video> keeps its file open and the engine cannot move it into output/: let go first.
    async function releasePreviews(card: HTMLElement): Promise<void> {
      const vids = card.querySelectorAll('video');
      for (const v of vids) {
        v.pause();
        v.removeAttribute('src');
        v.load();
      }
      if (vids.length) await new Promise((r) => setTimeout(r, RELEASE_MS));
    }

    /** The request itself; `begin` has already disabled the card. */
    async function send(card: HTMLElement, item: ReviewItem, action: ReviewAction, body: unknown, after: (r: ActionResult) => void): Promise<void> {
      try {
        if (action === 'approve' || action === 'reject' || action === 'pick') await releasePreviews(card);
        after(await clip.post<ActionResult>(item.actionPath(action), body));
      } catch (e) {
        toast(e instanceof Error ? e.message : String(e), true); // 404/409: nothing changed
      } finally {
        guard.end(item.key);
        nodes.delete(item.key); // rebuilt either way: puts the player back after a refusal
        card.remove();
        await poll();
      }
    }

    const approvedToast = (file: string | null) => (r: ActionResult) => {
      const a = r?.approve ?? {};
      if (a.error || r?.message) toast(a.error || r?.message || '', true);
      else toast(`Approved: output/${previewName(file)}.mp4${a.note ? ` (${a.note})` : ''}`);
    };

    // ------------------------------------------------------------ card pieces
    function videoNode(file: string): HTMLElement {
      const box = el('div', 'media');
      const v = el('video', 'preview');
      v.controls = true;
      v.preload = 'metadata';
      v.playsInline = true;
      v.src = clipMediaUrl('previews', file);
      box.append(v);
      return box;
    }

    function captionNode(cutPlan: string | null): HTMLElement | null {
      const c = postCaption(cutPlan);
      if (!c) return null;
      const box = el('div', 'post-caption small-text');
      if (c.caption !== undefined) box.append(el('div', undefined, c.caption));
      for (const o of c.own) box.append(el('div', 'muted', o));
      if (c.head !== undefined) box.append(el('div', 'muted', c.head));
      for (const w of c.warnings) box.append(el('div', 'warn', w));
      return box;
    }

    function cutPlanNode(label: string, cutPlan: string | null): HTMLElement {
      const d = el('details', 'cut-plan');
      d.append(el('summary', undefined, label), el('pre', 'output', cutPlan || 'No cut plan saved for this version.'));
      return d;
    }

    function action(label: string, cls: string, act: string, onClick: () => void): HTMLButtonElement {
      const b = button(label, onClick);
      if (cls) b.className = cls;
      b.dataset.act = act;
      return b;
    }

    function rejectButton(card: HTMLElement, item: ReviewItem): HTMLButtonElement {
      return action('Reject', 'danger', 'reject', () => {
        if (!begin(card, item.key)) return;
        const input = el('input');
        input.type = 'text';
        input.autocomplete = 'off';
        const label = el('label', 'form', 'Why? (optional)');
        label.append(input);
        const where = item.source === 'stream' ? 'The inbox fragment goes to the Recycle Bin.' : item.long ? 'The downloaded stream footage stays.' : 'The files in inbox/ stay.';
        input.addEventListener('keydown', (k) => {
          if (k.key === 'Enter') {
            k.preventDefault();
            dialogOk.click(); // Enter = Reject, not Cancel
          }
        });
        const asked = ask([el('p', undefined, `Reject ${item.title}?`), label, el('p', 'muted small-text', `Its previews are deleted. ${where}`)], 'Reject');
        input.focus();
        void asked.catch(() => false).then((ok) => {
          if (!ok) return cancel(card, item.key);
          return send(card, item, 'reject', { reason: input.value.trim() }, () => toast('Rejected'));
        });
      });
    }

    function retryButton(card: HTMLElement, item: ReviewItem): HTMLButtonElement {
      return action('Retry', 'primary', 'retry', () => {
        if (!begin(card, item.key)) return;
        void send(card, item, 'retry', {}, () => toast('Sent back to Claude for a new version'));
      });
    }

    function approveButton(card: HTMLElement, item: ReviewItem, version: number | null, file: string | null): HTMLButtonElement {
      return action(`Approve v${version}`, 'primary', 'approve', () => {
        if (!begin(card, item.key)) return;
        void ask(paragraphs(approveText(item, version, file)), 'Approve').catch(() => false).then((ok) => {
          if (!ok) return cancel(card, item.key);
          return send(card, item, 'approve', { version }, approvedToast(file));
        });
      });
    }

    function textarea(item: ReviewItem, label: string): HTMLTextAreaElement {
      const area = el('textarea');
      area.rows = 3;
      area.value = drafts.get(item.key) ?? '';
      area.placeholder = label;
      area.setAttribute('aria-label', label);
      area.addEventListener('input', () => drafts.set(item.key, area.value));
      return area;
    }

    // ------------------------------------------------------------ single card
    function singleCard(item: ReviewItem): HTMLElement {
      const card = el('article', 'review-card');
      card.dataset.key = item.key;
      const st = item.state;
      const failed = isFailed(st);
      const v = item.version;
      if (item.file) card.append(videoNode(item.file));
      else if (v) card.append(el('p', 'muted small-text', `This preview is on ${item.pc || 'another PC'}.`));
      const info = el('div', 'info');
      card.append(info);
      info.append(el('h3', undefined, item.title), el('p', 'muted small-text', metaLine(item)));
      const cap = captionNode(item.cutPlan);
      if (cap) info.append(cap);
      if (st === 'rendering' || st === 'feedback') info.append(el('p', 'making', 'Claude is making a new version.'));
      else if (failed) info.append(el('p', 'errors', failedText(st)));

      if (st === 'preview') {
        const fb = el('div', 'fb-form');
        fb.hidden = !open.has(item.key);
        const area = textarea(item, `What should change in v${v}?`);
        const sendFb = action(`Send feedback on v${v}`, '', 'feedback', () => {
          const text = area.value.trim();
          if (!text) {
            area.focus();
            return toast('Write what should change first', true);
          }
          if (!begin(card, item.key)) return;
          void send(card, item, 'feedback', { version: v, text }, () => {
            drafts.delete(item.key);
            open.delete(item.key);
            toast('Feedback saved: Claude makes a new version');
          });
        });
        fb.append(area, sendFb);
        const toggle = action('Feedback', '', 'feedback-open', () => {
          fb.hidden = !fb.hidden;
          if (fb.hidden) open.delete(item.key);
          else {
            open.add(item.key);
            area.focus();
          }
          toggle.setAttribute('aria-expanded', String(!fb.hidden));
        });
        toggle.setAttribute('aria-expanded', String(!fb.hidden));
        const actions = el('div', 'actions');
        if (item.file) actions.append(approveButton(card, item, v, item.file));
        actions.append(toggle, rejectButton(card, item));
        info.append(actions, fb);
      } else if (failed) {
        const actions = el('div', 'actions');
        actions.append(retryButton(card, item));
        info.append(actions);
      }
      info.append(cutPlanNode('Cut plan', item.cutPlan));
      return card;
    }

    // ------------------------------------------------------------ A/B pair card
    function pairCard(item: ReviewItem): HTMLElement {
      const card = el('article', 'review-card pair');
      card.dataset.key = item.key;
      const ps = pairState(item)!;
      const key = item.key;
      const st = item.state;
      const p = item.pair!;
      const info = el('div', 'info');
      info.append(el('h3', undefined, item.title), el('p', 'muted small-text', `A/B pair, round ${ps.round} · ${item.source === 'stream' ? 'stream clip' : 'inbox'}`));
      if (st === 'feedback' || (st === 'rendering' && !p.pending.length)) info.append(el('p', 'making', 'Claude is making a new version.'));
      card.append(info);

      const done = (): void => {
        drafts.delete(key);
        whys.delete(key);
        modes.delete(key);
        open.delete(key);
      };
      let whyBox: HTMLInputElement | null = null;
      const why = (): string => (whyBox ? whyBox.value.trim() : '');
      const openers: HTMLButtonElement[] = [];

      const sideNode = (s: SideView): HTMLElement => {
        const box = el('section', 'pair-side');
        box.dataset.side = s.side;
        const head = el('p', 'side-head');
        head.append(el('b', undefined, s.label));
        head.append(document.createTextNode(`${s.v !== null ? ` · v${s.v}` : ''}${s.note ? ` · ${s.note}` : ''}`));
        box.append(head);
        if (s.file) box.append(videoNode(s.file));
        else if (s.elsewhere) box.append(el('p', 'muted small-text', s.elsewhere));
        if (s.status.text) box.append(el('p', s.status.kind === 'failed' ? 'errors' : s.status.kind === 'missing' ? 'muted small-text' : 'making', s.status.text));
        const actions = el('div', 'actions');
        if (s.button === 'retry') actions.append(retryButton(card, item));
        else if (s.button === 'approve') actions.append(approveButton(card, item, s.v, s.file));
        else if (s.button === 'pick') {
          actions.append(
            action(`Pick ${s.label}`, 'primary', 'pick', () => {
              if (!begin(card, key)) return;
              const paras = [...paragraphs(approveText(item, s.v, s.file)), el('p', undefined, 'Your pick is saved for the taste report.')];
              void ask(paras, `Pick ${s.label}`).catch(() => false).then((ok) => {
                if (!ok) return cancel(card, key);
                const w = why();
                return send(card, item, 'pick', { version: s.v, ...(w ? { why: w } : {}) }, (r) => {
                  done();
                  approvedToast(s.file)(r);
                });
              });
            }),
          );
          const fbOpen = action(`Pick ${s.label} + feedback`, '', 'pick-fb', () => openMode(s.side));
          fbOpen.dataset.side = s.side;
          openers.push(fbOpen);
          actions.append(fbOpen);
        }
        if (actions.childElementCount) box.append(actions);
        if (s.cutPlan !== null) {
          const cap = captionNode(s.cutPlan);
          if (cap) box.append(cap);
          box.append(cutPlanNode(`Cut plan of ${s.label}`, s.cutPlan));
        }
        return box;
      };

      const sides = el('div', 'pair-sides');
      sides.append(...ps.sides.map(sideNode));
      card.append(sides);

      const modeNow = (): FbMode => {
        const m = modes.get(key) ?? 'both';
        return openers.some((b) => (b.dataset.side ?? 'both') === m) ? m : 'both'; // a stale a / b: both
      };
      let fb: HTMLElement | null = null;
      let area: HTMLTextAreaElement | null = null;
      let sendBtn: HTMLButtonElement | null = null;
      const showBox = (isOpen: boolean, mode: FbMode): void => {
        if (!fb || !area || !sendBtn) return;
        fb.hidden = !isOpen;
        area.placeholder = FB_MODE[mode][1];
        area.setAttribute('aria-label', FB_MODE[mode][1]);
        sendBtn.textContent = FB_MODE[mode][0];
        for (const b of openers) b.setAttribute('aria-expanded', String(isOpen && (b.dataset.side ?? 'both') === mode));
      };
      function openMode(mode: FbMode): void {
        const willOpen = !(open.has(key) && modeNow() === mode); // the same button again closes; another switches
        modes.set(key, mode);
        if (willOpen) open.add(key);
        else open.delete(key);
        showBox(willOpen, mode);
        if (willOpen) area?.focus();
      }

      const lower = el('div', 'info');
      if (ps.canPick) {
        const label = el('label', 'form pick-why small-text', 'Why? (optional, saved with your pick)');
        whyBox = el('input');
        whyBox.type = 'text';
        whyBox.autocomplete = 'off';
        whyBox.value = whys.get(key) ?? '';
        whyBox.addEventListener('input', () => whys.set(key, whyBox!.value));
        label.append(whyBox);
        lower.append(label);
      }
      if (st === 'preview') {
        const shared = el('div', 'actions');
        if (item.version) {
          const both = action('Feedback on both', '', 'feedback-open', () => openMode('both'));
          openers.push(both);
          shared.append(both);
        }
        shared.append(rejectButton(card, item));
        const mode0 = ps.canPick ? modeNow() : 'both';
        area = textarea(item, FB_MODE[mode0][1]);
        sendBtn = action(FB_MODE[mode0][0], '', 'feedback', () => {
          const text = area!.value.trim();
          if (!text) {
            area!.focus();
            return toast('Write what should change first', true);
          }
          const mode = modeNow();
          if (!begin(card, key)) return;
          if (mode === 'both') {
            void send(card, item, 'feedback', { version: item.version, text: `(on both) ${text}` }, () => {
              done();
              toast('Feedback saved: Claude makes a new pair');
            });
            return;
          }
          const w = why();
          const side = ps.sides.find((x) => x.side === mode);
          void send(card, item, 'pick', { version: side?.v, ...(w ? { why: w } : {}), feedback: text }, () => {
            done();
            toast(`Picked ${mode.toUpperCase()}: Claude makes a new version with your feedback`);
          });
        });
        fb = el('div', 'fb-form');
        fb.append(area, sendBtn);
        lower.append(shared, fb);
        showBox(open.has(key), mode0);
      }
      if (lower.childElementCount) card.append(lower);
      return card;
    }

    // ------------------------------------------------------------ render and poll
    function render(): void {
      const msg = reviewEngineMessage(engines) ?? pollError;
      message.hidden = !msg;
      message.textContent = msg ?? '';
      list.hidden = !!msg;
      empty.hidden = !!msg || items.length > 0;
      if (msg) return;
      const seen = new Set<string>();
      items.forEach((item, idx) => {
        seen.add(item.key);
        const sig = cardSignature(item);
        let entry = nodes.get(item.key);
        if (!entry || entry.sig !== sig) {
          const node = item.kind === 'pair' ? pairCard(item) : singleCard(item);
          if (entry) entry.node.replaceWith(node);
          entry = { sig, node };
          nodes.set(item.key, entry);
        }
        applyDisabled(entry.node, item.key);
        if (list.children[idx] !== entry.node) list.insertBefore(entry.node, list.children[idx] ?? null);
      });
      for (const [key, entry] of nodes) {
        if (seen.has(key)) continue;
        entry.node.remove();
        nodes.delete(key);
        drafts.delete(key);
        whys.delete(key);
        modes.delete(key);
        open.delete(key);
      }
    }

    async function poll(): Promise<void> {
      if (!shown) return;
      if (reviewEngineMessage(engines)) return render(); // the engine is down: no request, no spinner
      const mine = ++seq;
      try {
        const data = await clip.get<unknown>('/api/review');
        if (mine !== seq) return; // a newer poll started meanwhile
        items = reviewItems(data);
        pollError = null;
      } catch (e) {
        if (mine !== seq) return;
        pollError = e instanceof EngineError && e.status === 0 ? 'The clip engine is not running.' : `Could not load the review list: ${e instanceof Error ? e.message : String(e)}`;
      }
      render();
    }

    const onEngines = (list2: EngineStatusLike[]): void => {
      engines = list2;
      pollError = null;
      render();
      if (shown) void poll(); // the engine came or went: refresh now
    };

    if (streamApp) {
      void streamApp.enginesStatus().then(onEngines).catch(() => {});
      streamApp.onEnginesStatus(onEngines);
    }

    return {
      show() {
        shown = true;
        void poll();
        timer = setInterval(() => void poll(), POLL_MS);
      },
      hide() {
        shown = false;
        if (timer) clearInterval(timer);
        timer = undefined;
        seq++; // drop an answer still on its way
      },
    };
  },
};
