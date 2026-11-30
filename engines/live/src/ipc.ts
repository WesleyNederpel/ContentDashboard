/** A message from the parent asking the engine to stop: `stop` (the app shell) or `shutdown` (the original supervisor). */
export function isStopMessage(m: unknown): boolean {
  if (typeof m !== 'object' || m === null) return false;
  const type = (m as { type?: unknown }).type;
  return type === 'stop' || type === 'shutdown';
}
