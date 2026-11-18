import { mkdirSync } from 'node:fs';
import { loadConfig } from '../src/config.ts';
import { Store } from '../src/db/store.ts';
import { isRealDataDir, seedDemo } from './seed-demo-lib.ts';

// Safety: demo names must never end up in the real database.
if (!process.env.STREAM_CREDITS_DATA_DIR) {
  console.error('Geweigerd: zet STREAM_CREDITS_DATA_DIR eerst op een tijdelijke map.');
  process.exit(1);
}

const config = loadConfig(process.env);
if (isRealDataDir(config.dataDir, process.env.APPDATA)) {
  console.error('Geweigerd: STREAM_CREDITS_DATA_DIR wijst naar de echte datamap (%APPDATA%\\stream-end-credits). Kies een tijdelijke map.');
  process.exit(1);
}

mkdirSync(config.dataDir, { recursive: true });
const store = Store.open(config.dbPath);
const id = seedDemo(store, new Date());
store.close();
console.log(`Demosessie ${id} aangemaakt in ${config.dbPath} (afgesloten; zichtbaar via /overlay?start=load).`);
