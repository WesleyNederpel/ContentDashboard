import { mkdirSync } from 'node:fs';
import { loadConfig } from '../src/config.ts';
import { Store } from '../src/db/store.ts';
import type { Person } from '../src/domain/types.ts';

// Safety: demo names must never end up in the real database.
if (!process.env.STREAM_CREDITS_DATA_DIR) {
  console.error('Refusing to run: set STREAM_CREDITS_DATA_DIR to a temporary directory first.');
  process.exit(1);
}

const config = loadConfig(process.env);
mkdirSync(config.dataDir, { recursive: true });
const store = Store.open(config.dbPath);

const now = new Date();
const at = (minutesAgo: number) => new Date(now.getTime() - minutesAgo * 60_000);
const person = (name: string): Person => ({ id: `demo-${name}`, login: name.toLowerCase(), name });

const LONG = 'Maximiliaan_De_Grote_Streamfan_NL_2024'.padEnd(40, 'x').slice(0, 40); // exactly 40 characters
const EMOJI = 'Vuurvlieg \u{1F525}\u{1F680}\u{1F389}';

const id = store.openSession('manual', at(180));

const chatters: Array<[string, number]> = [
  [LONG, 240],
  [EMOJI, 198],
  ['GebruikerC', 120],
  ['PixelPaula', 87],
  ['NachtUil', 64],
  ['Zeemeermin', 30],
  ['Laatste', 5],
];
for (const [name, count] of chatters) {
  for (let i = 0; i < count; i++) store.incrementChat(id, person(name), at(150 - (i % 100)));
}

let n = 0;
function ev(type: 'sub' | 'resub' | 'giftsub' | 'cheer', name: string | null, amount: number, minutesAgo: number): void {
  store.insertEvent({
    sessionId: id,
    source: 'twitch',
    externalId: `demo-${++n}`,
    type,
    user: name ? person(name) : null,
    amount,
    currency: null,
    occurredAt: at(minutesAgo),
    raw: {},
  });
}

ev('sub', 'NieuweSub', 1, 10);
ev('resub', 'TrouweFan', 14, 30);
ev('sub', EMOJI, 1, 50);
ev('resub', LONG, 6, 70);
ev('sub', 'PixelPaula', 1, 90);
ev('giftsub', 'GulleGijs', 10, 20);
ev('giftsub', null, 5, 40);
ev('giftsub', 'Sinterklaas', 3, 60);
ev('cheer', 'BitsBaas', 5000, 15);
ev('cheer', EMOJI, 1200, 35);
ev('cheer', null, 300, 55);

store.close();
console.log(`Seeded demo session ${id} in ${config.dbPath}`);
