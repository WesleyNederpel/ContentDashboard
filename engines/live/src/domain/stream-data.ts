import type { Store } from '../db/store.ts';
import { describeGoals, loadGoals, type GoalView } from './goals.ts';

/** `name` null = anonymous. Donation amounts in cents, bits as they are. */
export interface LatestItem {
  name: string | null;
  amount: number | null;
}
export interface StreamGoal {
  title: string;
  target: number;
  current: number | null;
}
export interface StreamDataFrame {
  type: 'streamData';
  latest: Record<'follower' | 'sub' | 'donation' | 'bits', LatestItem | null>;
  /** null = switched off */
  goals: Record<'donation' | 'subs', StreamGoal | null>;
}

export function buildStreamData(store: Store, follower: string | null, subTotal: number | null): StreamDataFrame {
  const latest = (types: Parameters<Store['latestEvent']>[0], withAmount: boolean): LatestItem | null => {
    const e = store.latestEvent(types);
    return e ? { name: e.user?.name ?? null, amount: withAmount ? e.amount : null } : null;
  };
  const goal = (g: GoalView): StreamGoal | null =>
    g.enabled ? { title: g.title, target: g.target, current: g.current } : null;
  const goals = describeGoals(store, loadGoals(store), subTotal);
  return {
    type: 'streamData',
    latest: {
      follower: follower === null ? null : { name: follower, amount: null },
      sub: latest(['sub', 'resub'], false),
      donation: latest(['donation'], true),
      bits: latest(['cheer'], true),
    },
    goals: { donation: goal(goals.donation), subs: goal(goals.subs) },
  };
}
