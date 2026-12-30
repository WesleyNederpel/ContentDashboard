import type { GoalsView, GoalView } from '../../src/domain/goals.ts';
import { getJson, sendJson, UNREACHABLE } from './api.ts';
import { el, errorMessages, field } from './form.ts';
import { parseEuros } from './model.ts';

/** One goal's fields. Money is typed in euros and stored in cents. */
function goalFields(title: string, g: GoalView, targetLabel: string, currentLabel: string, hint: string, money: boolean) {
  const on = el('input');
  on.type = 'checkbox';
  on.checked = g.enabled;
  const name = el('input');
  name.type = 'text';
  name.maxLength = 24;
  name.value = g.title;
  const show = (n: number): string => (money ? (n / 100).toFixed(2).replace(/\.00$/, '').replace('.', ',') : String(n));
  const read = (s: string): number => (money ? parseEuros(s) : /^\d+$/.test(s.trim()) ? Number(s) : Number.NaN);
  const text = (value: string): HTMLInputElement => {
    const i = el('input');
    i.type = 'text';
    i.inputMode = money ? 'decimal' : 'numeric';
    i.value = value;
    return i;
  };
  const target = text(g.target === 0 ? '' : show(g.target));
  const shown = g.current === null ? '' : show(g.current);
  const current = text(shown);
  current.disabled = g.current === null;
  const box = el('div', 'style-controls');
  box.append(field('Show in the overlays', on), field('Name', name), field(targetLabel, target), field(currentLabel, current));
  const nodes = [el('h3', undefined, title), box, el('p', 'muted', hint)];
  const value = (): Record<string, unknown> => ({
    enabled: on.checked,
    title: name.value,
    target: target.value.trim() === '' ? 0 : read(target.value),
    // Only sent when changed: otherwise a donation that came in meanwhile would be overwritten.
    ...(current.value.trim() !== shown ? { current: read(current.value) } : {}),
  });
  return { nodes, value };
}

/** The Goals tab: the donation goal and sub goal of the /stream overlays. */
export function showGoals(root: HTMLElement, token: number, current: () => number): void {
  const live = (): boolean => token === current();
  root.replaceChildren(el('h2', undefined, 'Goals'), el('p', 'muted', 'Loading...'));

  const build = (g: GoalsView, saved: boolean): void => {
    const donation = goalFields('Donation goal', g.donation, 'Target (€)', 'Collected so far (€)', 'New DonoLink donations are added by themselves. Change the collected amount to correct it or to start again.', true);
    const subs = goalFields(
      'Sub goal',
      g.subs,
      'Target (subs)',
      'Subs now',
      g.subs.current === null
        ? 'The number of subs comes from Twitch. It appears once an overlay is open and Twitch is connected.'
        : 'Follows your number of subs on Twitch. Change it if the count should start somewhere else.',
      false,
    );
    const errors = el('ul', 'errors');
    errors.hidden = true;
    const ok = el('p', 'ok', 'Saved. The overlays update right away.');
    ok.hidden = !saved;
    const save = el('button', 'button', 'Save');
    save.type = 'button';
    save.addEventListener('click', async () => {
      errors.hidden = true;
      ok.hidden = true;
      save.disabled = true;
      const fail = (msgs: string[]): void => {
        errors.replaceChildren(...msgs.map((m) => el('li', undefined, m)));
        errors.hidden = false;
      };
      try {
        const res = await sendJson<unknown>('PUT', '/api/goals', { donation: donation.value(), subs: subs.value() });
        if (!live()) return;
        if (res.status === 200) build(res.data as GoalsView, true);
        else fail(errorMessages(res.data, res.status));
      } catch (e) {
        if (live()) fail([e instanceof Error ? e.message : UNREACHABLE]);
      } finally {
        save.disabled = false;
      }
    });
    root.replaceChildren(el('h2', undefined, 'Goals'), ...donation.nodes, ...subs.nodes, errors, ok, save);
  };

  void getJson<GoalsView>('/api/goals').then(
    (g) => {
      if (live()) build(g, false);
    },
    (e: unknown) => {
      if (live()) root.replaceChildren(el('h2', undefined, 'Goals'), el('p', 'error', e instanceof Error ? e.message : UNREACHABLE));
    },
  );
}
