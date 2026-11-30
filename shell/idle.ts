export type IdleProbe = () => Promise<{ busy: boolean; reason?: string }>;

/** Safe to restart the app? The first busy probe wins its reason; a throwing probe counts as busy. */
export async function canInstallNow(probes: IdleProbe[]): Promise<{ ok: boolean; reason?: string }> {
  for (const probe of probes) {
    try {
      const r = await probe();
      if (r.busy) return { ok: false, reason: r.reason ?? 'unknown' };
    } catch {
      return { ok: false, reason: 'unknown' };
    }
  }
  return { ok: true };
}
