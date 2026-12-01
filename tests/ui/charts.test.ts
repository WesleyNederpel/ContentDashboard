import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chart, destroyChart } from '../../ui/charts.ts';

type Fake = { destroyed: boolean; canvas: unknown; config: any; destroy(): void };

function install(): { made: Fake[]; restore(): void } {
  const made: Fake[] = [];
  const byCanvas = new Map<unknown, Fake>();
  class FakeChart implements Fake {
    static defaults: any = { font: {} };
    static getChart(c: unknown): Fake | undefined {
      return byCanvas.get(c);
    }
    destroyed = false;
    canvas: unknown;
    config: any;
    constructor(canvas: unknown, config: any) {
      this.canvas = canvas;
      this.config = config;
      made.push(this);
      byCanvas.set(canvas, this);
    }
    destroy(): void {
      this.destroyed = true;
      byCanvas.delete(this.canvas);
    }
  }
  const g = globalThis as { Chart?: unknown };
  const before = g.Chart;
  g.Chart = FakeChart;
  return { made, restore: () => void (g.Chart = before) };
}

test('chart destroys the old chart on the same canvas and applies the defaults', () => {
  const fake = install();
  try {
    const canvas = {} as HTMLCanvasElement;
    chart(canvas, { type: 'line', options: { animation: true } });
    chart(canvas, { type: 'bar' });
    assert.equal(fake.made.length, 2);
    assert.equal(fake.made[0]!.destroyed, true);
    assert.equal(fake.made[1]!.destroyed, false);
    assert.equal(fake.made[0]!.config.options.responsive, true);
    assert.equal(fake.made[0]!.config.options.animation, true, 'the caller wins');
    assert.equal(fake.made[1]!.config.options.animation, false);
    destroyChart(canvas);
    assert.equal(fake.made[1]!.destroyed, true);
  } finally {
    fake.restore();
  }
});

test('chart without the Chart library draws nothing', () => {
  const g = globalThis as { Chart?: unknown };
  const before = g.Chart;
  delete g.Chart;
  try {
    assert.equal(chart({} as HTMLCanvasElement, { type: 'line' }), null);
    destroyChart({} as HTMLCanvasElement);
  } finally {
    g.Chart = before;
  }
});
