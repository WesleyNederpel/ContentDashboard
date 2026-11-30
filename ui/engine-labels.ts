export interface EngineStatusLike {
  name: string;
  state: string;
  reason?: string;
}

const STATE_LABEL: Record<string, string> = {
  running: 'Running',
  starting: 'Starting',
  off: 'Off',
  crashed: 'Crashed',
  port_in_use: 'Port in use',
  missing_runtime: 'Runtime missing',
};

const ENGINE_TITLE: Record<string, string> = { live: 'Live engine', clip: 'Clip engine' };

export function engineCardText(s: EngineStatusLike): { title: string; label: string; reason: string; ok: boolean } {
  return {
    title: ENGINE_TITLE[s.name] ?? `${s.name} engine`,
    label: STATE_LABEL[s.state] ?? s.state,
    reason: s.reason ?? '',
    ok: s.state === 'running',
  };
}
