import { createInterface } from 'node:readline/promises';
import { Writable } from 'node:stream';
import { loadConfig } from '../src/config.ts';
import { SecretStore, dpapiProtector } from '../src/twitch/secrets.ts';
import { saveYouTubeSetup, type YouTubeSecrets } from '../src/youtube/secrets.ts';

const config = loadConfig(process.env);
const store = new SecretStore<YouTubeSecrets>(config.youtubeSecretsPath, dpapiProtector);

async function ask(question: string, hidden: boolean): Promise<string> {
  let muted = false;
  const output = new Writable({
    write(chunk, _enc, cb) {
      if (!muted) process.stdout.write(chunk);
      cb();
    },
  });
  const rl = createInterface({ input: process.stdin, output, terminal: true });
  try {
    const pending = rl.question(question);
    muted = hidden;
    const answer = await pending;
    return answer.trim();
  } finally {
    rl.close();
    if (hidden) process.stdout.write('\n');
  }
}

const clientId = await ask('Client ID: ', false);
const clientSecret = await ask('Client Secret (invoer is verborgen): ', true);
if (!clientId || !clientSecret) {
  console.error('Client ID en Client Secret zijn allebei verplicht. Er is niets opgeslagen.');
  process.exit(1);
}

await saveYouTubeSetup(store, clientId, clientSecret, (m) => console.warn(m));

console.log('Opgeslagen (versleuteld met Windows DPAPI).');
console.log('Start de app en open http://localhost:4790/auth/youtube om in te loggen met je YouTube-kanaal.');
