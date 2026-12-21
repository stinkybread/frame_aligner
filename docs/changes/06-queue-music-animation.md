# 06 Queue, music and animation

20 December 2026, after the first full run on a movie.
**Owner:** Claude (with Vaibhav Bhat)

## New page order

**Videos, Sync, Export, Review, Queue.** Run is now called Queue.

Export comes before the queue, so it now sets up what the queue makes: the folder you choose there is saved with the
project and **Run full pipeline** exports to it. Before, the full pipeline always used the project's own folder. An export
folder that can't work, such as one on a drive that isn't connected, is reported before the run starts.

## The frame moves

Same drawing as before, now alive:

| When | What it does |
|---|---|
| Waiting | The bent frame and the straight one drift slowly apart |
| Running | One bent frame after another arrives, is pulled straight, locks with a glow, and makes room for the next |
| Done | Both sit exactly on top of each other, with a soft pulse |

While running, a dot travels out to a counter each time it goes up. If your computer is set to reduce motion, the picture stays still.

## Elevator music

The switch is on the Queue page, off to start with.

- It plays while the queue runs, whichever page you're on, and goes ding dong when the run finishes.
- Switching it on while nothing runs plays a 12-second sample.
- The choice and the volume are remembered.
- It is a small bossa nova band written for FrameAligner and played by the browser, so there is no music file and nothing to
  download. It repeats with small differences, and improvises every third time round.
- It uses under a tenth of one processor core on the test machine.

## Nothing tied to one computer

- Settings says "graphics card" or "processor" instead of the model name, and the app no longer passes the name on.
- New installations keep projects in a `FrameAligner Projects` folder in the user's own folder, not on a fixed drive. A folder you
  chose before is still remembered.
- Examples in the app and the tests no longer use particular movies or drives.

**Main files:** `web/src/components/AlignVisual.jsx`, `web/src/music.js`, `web/src/useMusic.js`, `web/src/App.jsx`, `server/api.py`
