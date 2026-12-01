import { createRouter } from './router.ts';
import { homeScreen } from './screens/home.ts';
import { liveScreen } from './screens/live.ts';
import { placeholderScreen } from './screens/placeholder.ts';
import { settingsScreen } from './screens/settings.ts';

createRouter(document.getElementById('sidebar')!, document.getElementById('content')!, [
  homeScreen,
  liveScreen,
  placeholderScreen('review', 'Review'),
  placeholderScreen('activity', 'Activity'),
  placeholderScreen('videos', 'Videos & Posting'),
  placeholderScreen('stats', 'Stats'),
  placeholderScreen('library', 'Library'),
  settingsScreen,
]);
