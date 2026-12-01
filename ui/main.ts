import { createRouter } from './router.ts';
import { createActivityScreen } from './screens/activity.ts';
import { createHomeScreen } from './screens/home.ts';
import { liveScreen } from './screens/live.ts';
import { placeholderScreen } from './screens/placeholder.ts';
import { reviewScreen } from './screens/review.ts';
import { settingsScreen } from './screens/settings.ts';
import { statsScreen } from './screens/stats.ts';
import { videosScreen } from './screens/videos.ts';

const router = createRouter(document.getElementById('sidebar')!, document.getElementById('content')!, [
  createHomeScreen((id) => router.show(id)),
  liveScreen,
  reviewScreen,
  createActivityScreen((id) => router.show(id)),
  videosScreen,
  statsScreen,
  placeholderScreen('library', 'Library'),
  settingsScreen,
]);
