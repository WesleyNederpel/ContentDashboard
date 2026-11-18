import { spawn } from 'node:child_process';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadConfig } from '../src/config.ts';
import { createLogger } from '../src/log.ts';
import { createSupervisor } from './supervise-policy.ts';

const repoRoot = resolve(fileURLToPath(new URL('..', import.meta.url)));
const log = createLogger(loadConfig(process.env).logDir);

const supervisor = createSupervisor({
  spawn: () => spawn(process.execPath, ['src/main.ts'], { cwd: repoRoot, stdio: 'ignore', windowsHide: true }),
  now: () => Date.now(),
  setTimer: (fn, ms) => setTimeout(fn, ms),
  clearTimer: (h) => clearTimeout(h as NodeJS.Timeout),
  log,
  onStopped: () => {
    log.info('supervisor stopped');
    process.exit(0);
  },
});

process.on('SIGINT', () => supervisor.stop('SIGINT'));
process.on('SIGTERM', () => supervisor.stop('SIGTERM'));
supervisor.start();
