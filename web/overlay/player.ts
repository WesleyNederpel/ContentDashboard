export type Phase = 'idle' | 'loading' | 'fadingIn' | 'scrolling' | 'fadingOut' | 'stopping';
export type PlayerInput =
  | { type: 'activate'; test?: boolean }
  | { type: 'deactivate' }
  | { type: 'loaded'; runId: number }
  | { type: 'phaseDone'; runId: number };
export interface PlayerState {
  phase: Phase;
  runId: number;
  /** True while the current run shows test credits. Set on each new run. */
  test: boolean;
}

export const TIMINGS = { fetchTimeoutMs: 3000, fadeInMs: 1000, fadeOutMs: 2000, stopMs: 500 } as const;

/** True while a real (non-test) run is anywhere in its cycle. */
export function realRunActive(s: PlayerState): boolean {
  return !s.test && s.phase !== 'idle';
}

/** Pure transition function. Events carrying a stale runId are ignored, so only one run is ever live. */
export function next(s: PlayerState, i: PlayerInput): PlayerState {
  switch (i.type) {
    case 'activate':
      // Real credits always win: a test play never touches a real run that is not idle.
      if (i.test && realRunActive(s)) return s;
      // A run that is still starting up (loading/fadingIn) is kept, unless a real activate arrives during a test run;
      // anything else is superseded by a new run.
      if ((s.phase === 'loading' || s.phase === 'fadingIn') && (!s.test || !!i.test)) return s;
      return { phase: 'loading', runId: s.runId + 1, test: !!i.test };
    case 'deactivate':
      if (s.phase === 'idle' || s.phase === 'stopping') return s;
      return { phase: 'stopping', runId: s.runId, test: s.test };
    case 'loaded':
      if (i.runId !== s.runId || s.phase !== 'loading') return s;
      return { phase: 'fadingIn', runId: s.runId, test: s.test };
    case 'phaseDone': {
      if (i.runId !== s.runId) return s;
      const after: Partial<Record<Phase, Phase>> = {
        fadingIn: 'scrolling',
        scrolling: 'fadingOut',
        fadingOut: 'idle',
        stopping: 'idle',
      };
      const phase = after[s.phase];
      return phase ? { phase, runId: s.runId, test: s.test } : s;
    }
  }
}
