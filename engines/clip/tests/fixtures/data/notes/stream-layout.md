---
type: reference
tags: [test-fixture]
---
# Stream layout (test fixture)

Geometry only: crop boxes `[x, y, w, h]` in source pixels, enough for the layout tests.

```json
{
  "profiles": {
    "vertical": {
      "source_size": [1080, 1920],
      "facecam": [220, 105, 600, 356],
      "gameplay": [108, 605, 864, 1025],
      "hide": [],
      "face_height": 640,
      "game_focus_x": 0.5
    },
    "horizontal": {
      "source_size": [1920, 1080],
      "facecam": [40, 425, 420, 249],
      "gameplay": [505, 0, 912, 1080],
      "hide": [[1425, 0, 495, 160], [1740, 970, 180, 80]],
      "face_height": 640,
      "game_focus_x": 0.5
    }
  }
}
```
