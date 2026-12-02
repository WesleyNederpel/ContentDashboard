import { engineCardText, type EngineStatusLike } from '../engine-labels.ts';
import type { ScreenId } from '../router.ts';

export type HomeCard = {
  id: 'live' | 'engines' | 'claude' | 'discord' | 'review' | 'posts' | 'setup' | 'setup-check';
  title: string;
  value: string;
  tone: 'ok' | 'warn' | 'bad' | 'off';
  detail?: string;
  goTo?: ScreenId;
};

/** The engines' answers; `null` = the call failed (engine down, or the route answered an error). */
export type HomeInput = {
  engines: EngineStatusLike[];
  live: ({ session?: unknown } & Record<string, unknown>) | null;
  claude: ({ active?: boolean } & Record<string, unknown>) | null;
  discord: ({ on?: boolean; status?: string } & Record<string, unknown>) | null;
  review: { state?: string }[] | null;
  posting: ({ clips?: { name: string; slot?: string | null; slot_at?: string | null; [k: string]: unknown }[] } & Record<string, unknown>) | null;
  /** The setup check's problem line (`setupSummary`); null/absent = nothing missing. */
  setupSummary?: string | null;
  /** Epoch ms; for tests. */
  now?: number;
};

const CLIP_DOWN = 'Clip engine not running';

function stateOf(engines: EngineStatusLike[], name: string): string {
  return engines.find((e) => e.name === name)?.state ?? 'off';
}

function nextSlot(clips: NonNullable<HomeInput['posting']>['clips'] & object, now: number) {
  const slotted = clips.filter((c) => c.slot);
  const time = (c: { slot_at?: string | null }): number => (c.slot_at ? Date.parse(c.slot_at) : NaN);
  const sorted = [...slotted].sort((a, b) => (time(a) || 0) - (time(b) || 0));
  return sorted.find((c) => !(time(c) < now));
}

export function homeBoard(input: HomeInput): HomeCard[] {
  const now = input.now ?? Date.now();
  const liveUp = stateOf(input.engines, 'live') === 'running';
  const clipState = stateOf(input.engines, 'clip');
  const clipUp = clipState === 'running';
  const clipDown = (id: HomeCard['id'], title: string, goTo?: ScreenId): HomeCard => ({
    id,
    title,
    value: clipState === 'starting' ? 'Clip engine starting' : CLIP_DOWN,
    tone: 'off',
    ...(goTo ? { goTo } : {}),
  });
  const cards: HomeCard[] = [];

  // Live
  if (!liveUp) {
    cards.push({ id: 'live', title: 'Stream', value: 'The live engine is not running', tone: 'off', goTo: 'live' });
  } else if (!input.live) {
    cards.push({ id: 'live', title: 'Stream', value: 'Status unknown', tone: 'warn', goTo: 'live' });
  } else if (input.live.session) {
    cards.push({ id: 'live', title: 'Stream', value: 'Live now', tone: 'ok', goTo: 'live' });
  } else {
    cards.push({ id: 'live', title: 'Stream', value: 'Offline', tone: 'off', goTo: 'live' });
  }

  // Engines
  // `off` with a reason (the shell's "not configured") is a problem; a plain `off` is switched off on purpose.
  const offWhy = input.engines.filter((e) => e.state === 'off' && e.reason);
  const problems = [...input.engines.filter((e) => e.state !== 'running' && e.state !== 'off'), ...offWhy];
  const lines = input.engines.map((e) => {
    const t = engineCardText(e);
    return `${t.title}: ${t.label}${t.reason ? ` (${t.reason})` : ''}`;
  });
  const bad = input.engines.some((e) => ['crashed', 'port_in_use', 'missing_runtime'].includes(e.state));
  cards.push({
    id: 'engines',
    title: 'Engines',
    value:
      input.engines.length === 0
        ? 'Not started yet'
        : problems.length === 0
          ? 'All running'
          : bad
            ? 'Needs attention'
            : input.engines.some((e) => e.state === 'starting')
              ? 'Starting'
              : `${engineCardText(offWhy[0]).title} off`,
    tone: input.engines.length === 0 ? 'off' : bad ? 'bad' : problems.length ? 'warn' : input.engines.every((e) => e.state === 'running') ? 'ok' : 'off',
    ...(lines.length ? { detail: lines.join('\n') } : {}),
  });

  // Claude
  if (!clipUp) cards.push(clipDown('claude', 'Claude'));
  else if (!input.claude) cards.push({ id: 'claude', title: 'Claude', value: 'Claude status unknown', tone: 'warn' });
  else if (input.claude.active) cards.push({ id: 'claude', title: 'Claude', value: 'Claude active', tone: 'ok' });
  else cards.push({ id: 'claude', title: 'Claude', value: 'Waiting for Claude (open a session)', tone: 'warn' });

  // Discord
  if (!clipUp) cards.push(clipDown('discord', 'Discord', 'settings'));
  else if (!input.discord) cards.push({ id: 'discord', title: 'Discord', value: 'Status unknown', tone: 'warn', goTo: 'settings' });
  else if (!input.discord.on) cards.push({ id: 'discord', title: 'Discord', value: 'Off', tone: 'off', goTo: 'settings' });
  else if (input.discord.status === 'connected') cards.push({ id: 'discord', title: 'Discord', value: 'Connected', tone: 'ok', goTo: 'settings' });
  else cards.push({ id: 'discord', title: 'Discord', value: 'Not connected', tone: 'warn', detail: input.discord.status ?? '', goTo: 'settings' });

  // Review
  if (!clipUp) cards.push(clipDown('review', 'Review', 'review'));
  else if (!input.review) cards.push({ id: 'review', title: 'Review', value: 'Status unknown', tone: 'warn', goTo: 'review' });
  else {
    const n = input.review.filter((i) => i.state === 'preview').length;
    cards.push({
      id: 'review',
      title: 'Review',
      value: n ? `${n} waiting` : 'Nothing waiting',
      tone: n ? 'warn' : 'ok',
      goTo: 'review',
    });
  }

  // Posts
  if (!clipUp) cards.push(clipDown('posts', 'Posts today'));
  else if (!input.posting) cards.push({ id: 'posts', title: 'Posts today', value: 'No list for today', tone: 'off' });
  else {
    const clips = input.posting.clips ?? [];
    const next = nextSlot(clips, now);
    const count = `${clips.length} ${clips.length === 1 ? 'clip' : 'clips'} today`;
    cards.push(
      next
        ? { id: 'posts', title: 'Posts today', value: `${next.slot} ${next.name}`, tone: 'ok', detail: count }
        : clips.some((c) => c.slot)
          ? { id: 'posts', title: 'Posts today', value: 'No more posts today', tone: 'off', detail: count }
          : { id: 'posts', title: 'Posts today', value: 'Nothing planned today', tone: 'off' },
    );
  }

  // Setup (only when the clip engine cannot work)
  const clipStatus = input.engines.find((e) => e.name === 'clip');
  if (clipStatus && ['missing_runtime', 'crashed', 'port_in_use'].includes(clipStatus.state)) {
    const t = engineCardText(clipStatus);
    cards.push({ id: 'setup', title: 'Setup', value: `Clip engine: ${t.label}`, tone: 'bad', detail: t.reason, goTo: 'settings' });
  } else if (clipStatus?.state === 'off' && clipStatus.reason === 'not configured') {
    cards.push({ id: 'setup', title: 'Setup', value: 'Choose the ClipEditor folder', tone: 'warn', goTo: 'settings' });
  }
  if (input.setupSummary) cards.push({ id: 'setup-check', title: 'Setup', value: input.setupSummary, tone: 'warn', goTo: 'settings' });
  return cards;
}
