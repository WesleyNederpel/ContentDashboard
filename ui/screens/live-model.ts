import { engineCardText, type EngineStatusLike } from '../engine-labels.ts';

export const LIVE_BASE = 'http://127.0.0.1:4790';

/** The browser-source URLs for OBS. They are fixed: OBS scenes already point at them. */
export function obsUrls(): { label: string; url: string }[] {
  return [
    { label: 'Credits overlay', url: `${LIVE_BASE}/overlay` },
    { label: 'Chat', url: `${LIVE_BASE}/chat` },
    { label: 'Stream: facecam', url: `${LIVE_BASE}/stream?scene=facecam` },
    { label: 'Stream: gameplay', url: `${LIVE_BASE}/stream?scene=gameplay` },
    { label: 'Stream: Words on Stream', url: `${LIVE_BASE}/stream?scene=wos` },
  ];
}

/** What the screen says instead of the panel while the live engine is not running; null when it runs. */
export function liveEngineMessage(engines: EngineStatusLike[]): string | null {
  const live = engines.find((e) => e.name === 'live');
  if (live?.state === 'running') return null;
  if (!live) return 'The live engine is not running. Waiting for its status.';
  const { label, reason } = engineCardText(live);
  return `The live engine is not running (${label.toLowerCase()}${reason ? `: ${reason}` : ''}). The panel comes back by itself when it starts.`;
}

/** Why Live is not here when streams is off on this PC; null when streams is on. */
export function liveOffText(streamsOn: boolean, streamer: string, thisPc: string): string | null {
  if (streamsOn) return null;
  const s = streamer.trim().toUpperCase();
  if (s && s !== thisPc.trim().toUpperCase()) return `Live runs on ${s}. Switch streams on in Settings → This PC to run it here.`;
  return 'Streams is off on this PC. Switch it on in Settings → This PC.';
}
