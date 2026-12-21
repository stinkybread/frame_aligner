# 10 Themes, music and deleting

21 December 2026
**Owner:** Claude (with Vaibhav Bhat)

## Themes

**Theme** at the top right has four: **Rose** (the one you know), **Sky** (light blue), **Dusk** (sunset over indigo) and **Pitch black**.
Coloured panels, icons, charts, the animated frame and the tab icon all change with it. The area where you compare LR and HR stays neutral grey, so
nothing tints how you judge colour. The browser remembers your choice.

## Elevator music

- It plays by default whenever anything runs: syncing, aligning, exporting or checking.
- The **Music** switch at the top right turns it on or off. There is no volume slider; use the volume of your PC.
- It is the same bossa nova as before, looping for the whole run. Version 1.1.0 also shuffled in a Mexican waltz, a Japanese koto and an Indian sitar tune.
  They sounded off, so 1.1.1 took them out until there are better ones. Their code is in git, in version 1.1.0 of `web/src/music.js`.
- If you reload the page during a run, the browser keeps it silent until you click something.

## Stop buttons

They say what they stop: **Stop this run**, **Stop syncing**, **Stop exporting**, **Stop checking**. Syncing and exporting had none before. They are red in every theme. Music is no longer next to them.

## Delete a project

The bin on a project card asks first.

- **Box not ticked:** the project leaves the list and everything stays on disk. Opening its folder brings it back.
- **Box ticked:** also deletes what FrameAligner made in that folder: frames, the dataset exported inside it, syncs and settings. This can't be undone.

It never deletes your videos, other files in the folder, or datasets exported somewhere else. A project can't be deleted while it runs.

## A blank page on some Windows PCs

Found by a friend. Another program can register `.js` files in Windows as plain text, and browsers refuse to run those. FrameAligner now sets the
right types itself.

## How it was checked

A full run in a real browser, with every page looked at in the themes. Text colours were measured for contrast.

**Main files:** `web/src/themes.css`, `web/src/themes.js`, `web/src/music.js`, `web/src/components/` (`ThemePicker`, `MusicControl`, `DeleteProject`), `framealigner/workspace.py`, `server/api.py`
