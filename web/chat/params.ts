export interface ChatParams {
  size: number;
  bg: number;
}

const DEFAULT_SIZE = 30;

function num(raw: string | null): number | null {
  if (raw === null || raw.trim() === '') return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

export function parseParams(search: string): ChatParams {
  const q = new URLSearchParams(search);
  const size = num(q.get('size'));
  const bg = num(q.get('bg'));
  return {
    size: size === null ? DEFAULT_SIZE : Math.min(120, Math.max(10, Math.round(size))),
    bg: bg === null ? 0 : Math.min(1, Math.max(0, bg)),
  };
}
