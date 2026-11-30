import type { App } from 'electron';

/**
 * Returns true when this process owns the single-instance lock.
 * A second start gets false (and should quit); the first instance's
 * `onSecondInstance` callback runs so it can show its window.
 */
export function acquireSingleInstance(app: App, onSecondInstance: () => void): boolean {
  if (!app.requestSingleInstanceLock()) return false;
  app.on('second-instance', onSecondInstance);
  return true;
}
