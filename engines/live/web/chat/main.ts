import { chatList, isChatFrame } from './list.ts';
import { connectLive } from './live.ts';
import { parseParams } from './params.ts';
import { renderMessage } from './render.ts';

const params = parseParams(location.search);
document.documentElement.style.setProperty('--size', `${params.size}px`);
document.documentElement.style.setProperty('--bg', String(params.bg));

const apply = chatList(document.getElementById('chat') as HTMLElement, renderMessage);
connectLive('chat', (frame) => {
  if (isChatFrame(frame)) apply(frame);
});
