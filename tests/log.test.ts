import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readdirSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createLogger } from '../src/log.ts';

test('logger writes one file per day and deletes files older than 14 days', () => {
  const dir = mkdtempSync(join(tmpdir(), 'sec-log-'));
  try {
    writeFileSync(join(dir, '2026-01-01.log'), 'old\n');
    writeFileSync(join(dir, '2026-02-08.log'), 'recent\n');
    writeFileSync(join(dir, 'notes.txt'), 'keep\n');
    let now = new Date(2026, 1, 10, 12, 0, 0); // local 2026-02-10
    const log = createLogger(dir, () => now);
    log.info('first', { n: 1 });
    log.warn('second');
    now = new Date(2026, 1, 11, 9, 0, 0);
    log.error('third', { reason: 'x' });

    const files = readdirSync(dir).sort();
    assert.deepEqual(files, ['2026-02-08.log', '2026-02-10.log', '2026-02-11.log', 'notes.txt']);
    const day1 = readFileSync(join(dir, '2026-02-10.log'), 'utf8').trim().split('\n');
    assert.equal(day1.length, 2);
    assert.match(day1[0]!, /INFO first \{"n":1\}$/);
    assert.match(day1[1]!, /WARN second$/);
    const day2 = readFileSync(join(dir, '2026-02-11.log'), 'utf8');
    assert.match(day2, /ERROR third \{"reason":"x"\}/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
