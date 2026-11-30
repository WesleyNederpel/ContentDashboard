/** Vertical offset in px at `elapsedMs`: time-based, independent of frame rate. */
export function scrollOffset(elapsedMs: number, speedPxPerSec: number, startY: number): number {
  return startY - (speedPxPerSec * elapsedMs) / 1000;
}

/** Time for the content to travel from below the viewport until fully past the top. */
export function scrollDurationMs(contentHeight: number, viewportHeight: number, speedPxPerSec: number): number {
  return Math.ceil(((contentHeight + viewportHeight) / speedPxPerSec) * 1000);
}
