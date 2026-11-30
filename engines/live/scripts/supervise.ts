import { spawn } from 'node:child_process';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadConfig } from '../src/config.ts';
import { createLogger } from '../src/log.ts';
import { createSupervisor } from './supervise-policy.ts';

const repoRoot = resolve(fileURLToPath(new URL('..', import.meta.url)));
const config = loadConfig(process.env);
const log = createLogger(config.logDir);

const supervisor = createSupervisor({
  spawn: () => spawn(process.execPath, ['src/main.ts'], { cwd: repoRoot, stdio: ['ignore', 'ignore', 'ignore', 'ipc'], windowsHide: true }),
  probe: async () => {
    try {
      await fetch(`http://127.0.0.1:${config.port}/api/status`, { signal: AbortSignal.timeout(1000) });
      return true;
    } catch {
      return false;
    }
  },
  now: () => Date.now(),
  setTimer: (fn, ms) => setTimeout(fn, ms),
  clearTimer: (h) => clearTimeout(h as NodeJS.Timeout),
  log,
  onStopped: () => {
    log.info('supervisor stopped');
    process.exit(0);
  },
});

process.on('SIGINT', () => supervisor.stop());
process.on('SIGTERM', () => supervisor.stop());
supervisor.start();
