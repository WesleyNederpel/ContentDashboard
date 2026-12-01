import { button, el } from './dom.ts';

/** Toasts and a confirm dialog for a screen (styled by the `review-toasts` / `review-dialog` rules of style.css). */
export function createFeedback(): {
  nodes: HTMLElement[];
  toast(text: string, err?: boolean): void;
  confirm(paras: Node[], okLabel: string): Promise<boolean>;
} {
  const toasts = el('div', 'review-toasts');
  toasts.setAttribute('role', 'status');
  const dialog = el('dialog', 'review-dialog');
  const body = el('div');
  const cancel = button('Cancel', () => {});
  cancel.value = 'cancel';
  cancel.type = 'submit';
  const ok = button('OK', () => {});
  ok.value = 'ok';
  ok.type = 'submit';
  ok.className = 'primary';
  const buttons = el('div', 'dialog-buttons');
  buttons.append(cancel, ok);
  const form = el('form');
  form.method = 'dialog';
  form.append(body, buttons);
  dialog.append(form);
  return {
    nodes: [toasts, dialog],
    toast(text, err = false) {
      const t = el('div', err ? 'err' : undefined, text);
      toasts.append(t);
      setTimeout(() => t.remove(), err ? 9000 : 4000);
    },
    confirm(paras, okLabel) {
      body.replaceChildren(...paras);
      ok.textContent = okLabel;
      dialog.returnValue = ''; // else an Esc after an earlier OK would confirm this one
      dialog.showModal();
      return new Promise((resolve) => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'ok'), { once: true }));
    },
  };
}
