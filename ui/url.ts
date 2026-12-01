/** A link from the engine's data (or a hand-typed one) is only ever followed when it is http(s); '' otherwise. */
export const safeUrl = (u: unknown): string => {
  const s = typeof u === 'string' ? u : u == null ? '' : String(u);
  return /^https?:\/\//i.test(s) ? s : '';
};
