import { createRouter } from './router.ts';
import { createHomeScreen } from './screens/home.ts';
import { liveScreen } from './screens/live.ts';
import { placeholderScreen } from './screens/placeholder.ts';
import { settingsScreen } from './screens/settings.ts';

const router = createRouter(document.getElementById('sidebar')!, document.getElementById('content')!, [
  createHomeScreen((id) => router.show(id)),
  liveScreen,
  placeholderScreen('review', 'Review'),
  placeholderScreen('activity', 'Activity'),
  placeholderScreen('videos', 'Videos & Posting'),
  placeholderScreen('stats', 'Stats'),
  placeholderScreen('library', 'Library'),
  settingsScreen,
]);
