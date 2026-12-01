/** The vendored Chart.js (a plain script, loaded before main.js) as far as the screens use it. */
export type ChartInstance = { destroy(): void; update(mode?: string): void; scales: Record<string, { getValueForPixel(px: number): number | undefined }> };
// The config is Chart.js's own, large and untyped here: the screens write it, Chart.js checks it.
type ChartConfig = { type: string; options?: Record<string, unknown> } & Record<string, unknown>;
type ChartStatic = {
  new (canvas: HTMLCanvasElement, config: ChartConfig): ChartInstance;
  getChart(canvas: HTMLCanvasElement): ChartInstance | undefined;
  defaults: { color: string; borderColor: string; font: { family: string } };
};

const lib = (): ChartStatic | undefined => (globalThis as { Chart?: ChartStatic }).Chart;

/** A CSS custom property of :root (ui/style.css); '' outside a page. */
export function token(name: string): string {
  return typeof document === 'undefined' ? '' : getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export function destroyChart(canvas: HTMLCanvasElement): void {
  lib()?.getChart(canvas)?.destroy();
}

/** Draws `config` on `canvas`, destroying the chart that was on that canvas first. null when Chart.js did not load. */
export function chart(canvas: HTMLCanvasElement, config: ChartConfig): ChartInstance | null {
  const Chart = lib();
  if (!Chart) return null;
  Chart.getChart(canvas)?.destroy();
  Chart.defaults.color = token('--text-muted');
  Chart.defaults.borderColor = token('--border');
  Chart.defaults.font.family = token('--font') || 'Segoe UI, system-ui, sans-serif';
  return new Chart(canvas, { ...config, options: { responsive: true, maintainAspectRatio: false, animation: false, ...config.options } });
}
