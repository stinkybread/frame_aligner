# Plan: FrameAligner 1.2 to 1.6

Written 21 December 2026, when FrameAligner was at 1.1.5.

**Done so far:** all 5 steps (1.2.0 through 1.6.0):
- Step 1 (`1.2.0`, Claude): [13 Queue, pause, alerts and shutdown](changes/13-queue-pause-alerts-shutdown.md)
- Polish (`1.2.1`, Antigravity): [14 Ownership log and queue polish](changes/14-ownership-and-queue-fixes.md)
- Step 2 (`1.3.0`, Antigravity): [15 Presets, mosaic, covers and summaries](changes/15-presets-mosaic-covers-summary.md)
- Step 3 (`1.4.0`, Antigravity): [16 Phone watch, Discord and Telegram](changes/16-phone-watch-discord-telegram.md)
- Step 4 (`1.5.0`, Antigravity): [17 Repeated openings and export dedupe](changes/17-repeated-openings-and-export-dedupe.md)
- Step 5 (`1.6.0`, Antigravity): [18 AI visual check](changes/18-ai-visual-check.md)

The new features come in five steps. Each step is its own version, with its own page in `docs/changes`, a row in `CHANGELOG.md`, tests, and a new Windows package, the same as every change so far. The order follows what depends on what. Steps 1 and 2 change how jobs run, and most of the later steps build on that.

| Step | Version | What you get | Size |
|---|---|---|---|
| 1 | 1.2.0 | Queue across projects, pause and resume, pick up after a crash, time left, an alert when done, shut down when all done | Large |
| 2 | 1.3.0 | Your own presets, frames filling in during a run, project covers, a summary at the end | Medium |
| 3 | 1.4.0 | Watch from your phone, messages to Discord and Telegram | Medium |
| 4 | 1.5.0 | Repeated openings and endings handled once, not 26 times | Large |
| 5 | 1.6.0 | AI visual check of 5% of pairs, with a report | Large |

---

## Step 1 (1.2.0): Running jobs

### Queue more than one project
- **What you get.** You line up jobs from any project, e.g. *Sherlock Hound: full pipeline*, then *Angel Cop: export*, then *Roujin Z: align only*. They run one after another. You can reorder them, take one out, or add more while something is running. A new **Add to queue** button sits next to the run buttons.
- **How.** The queue is kept on the PC in FrameAligner's own settings folder, so it outlives a closed browser or a restart. Only one job runs at a time, because the GPU is shared. Each job reads its project's settings at the moment it starts, and the queue says so.

### Pause and resume
- **What you get.** A **Pause** button next to the red Stop button. A paused run holds its place inside a video and carries on from the exact same frame.
- **How.** The job already asks "should I stop?" between frames. While paused, that check simply waits. This works for every job type without touching the alignment code.
- **Worth knowing.** While paused, memory on the graphics card stays in use. If you want the card back, Stop frees it.

### Pick up after a crash or restart
- **What you get.** If FrameAligner closes partway through (power cut, Windows update, a crash), the next start asks: *"Sherlock Hound stopped at episode 14, 63% through. Carry on?"*
- **How.** Every frame is already saved the moment it's done, with its time in the video. On resume, the video carries on from just after the last saved frame. Its earlier frames stay where they are and are **not** moved to `previous`. Videos that had finished are skipped.

### Time left
- **What you get.** On the Queue page and in the browser tab: *"About 1 h 40 min left, done around 3:25 pm"*, both for the current video and for everything queued.
- **How.** Within a video, the estimate comes from how far through the video it is and how long that has taken. For videos not started yet, it uses how many seconds each minute of video has taken in this run. Those rates are also remembered from earlier runs, so the first video of a new project gets an estimate too. For the first couple of minutes it shows *"working out time left"* instead of a jumpy guess.

### Alert when a run finishes
- **What you get**, when a job or the whole queue ends, fails or needs you:
  - a short chime, with the elevator music dipping for it
  - a Windows notification from FrameAligner itself, which works even with the browser minimised or closed
  - the browser tab title shows progress while running (`62% · ep 14 · FrameAligner`) and `Done` or `Failed` at the end
  - a Discord or Telegram message too, once step 3 is in
- **How.** The Windows notification goes through PowerShell, which every Windows PC already has, so there's no new library.

### Shut down the PC when everything is done
- **What you get.** A plain switch on the Queue page: **Shut down when the queue is done**. It is off every time FrameAligner starts, so it never surprises you.
- **How.** When the last job ends, a 2-minute countdown appears with a large **Cancel shutdown** button. It also shows on your phone in step 3. The alert and messages go out first, then Windows shuts down.
- **Rules.** It doesn't shut down if you pressed Stop. It does shut down if some videos failed, because failures are skipped as always and listed in the message.

---

## Step 2 (1.3.0): Presets and the nicer touches

### Save my settings as a preset
- **What you get.** **Save as preset** in Settings. You name it (e.g. *LaserDisc NTSC, stretched capture*) and it then appears next to the built-in presets in every project. You can update, rename or delete it, and save it as a small `.json` file to give a friend or load theirs.
- **How.** It saves the processing settings only, never paths or videos. Presets live in FrameAligner's settings folder, not inside a project.

### Frames filling in during a run
- **What you get.** On the Queue page, each newly kept frame fades in as a small tile in a mosaic of about 48. The oldest drops off. Click a tile to open that frame in Review.
- **How.** The page already hears about every frame as it's saved. A new small-thumbnail address returns a tiny JPEG, limited to about one per second so it costs nothing noticeable.

### Project covers
- **What you get.** Every project card on Home shows a picture from that show, so Home looks like a shelf.
- **How.** After export the cover is the top-ranked frame. Before export it's the sharpest kept frame. A **Use as cover** button in Review lets you choose. It's saved as `cover.jpg` in the project folder.

### Summary at the end of a run
- **What you get.** When a job ends, a card shows the project, videos done and failed, frames kept and quarantined, tiles exported, time taken, and one before/after picture of the best frame.
- **How.** It's saved in the project folder as `summary.png` and `summary.md`, one per run, so you keep a history. It's also the picture that goes to Discord and Telegram.

---

## Step 3 (1.4.0): Other devices and messages

### Why the phone didn't work
The Windows starter runs FrameAligner on this computer's private address (`127.0.0.1`), which other devices can't reach. Reaching it from the network needs `--host 0.0.0.0`, and Windows Firewall then has to allow it. Phones also won't show browser notifications from a plain network address. That's a browser rule, and it's why phone alerts go through Telegram or Discord here.

### Decision: watch and control from other devices now, change things only on the PC
I'll build this now. It's useful, and it's safe if the line is drawn clearly.

| From another device you can | Only on the PC running FrameAligner |
|---|---|
| See the queue, time left, live frames and summaries | Browse for files or folders |
| Pause, resume, Stop | Create, open or delete projects |
| Cancel a pending shutdown | Change settings, presets or the queue |
| | Export, review, keep or quarantine frames |

- **Switching it on.** A setting, **Let other devices watch**, takes effect at the next start. The page then shows the network address and a QR code to scan with your phone.
- **Pairing.** The first time a phone connects, it asks for a 6-digit code shown on the PC. After that the phone is remembered. Without this, anyone on your Wi-Fi could press Stop.
- **How.** The other device gets a slim phone-sized page. The server itself refuses every PC-only action from other devices, so this doesn't rely only on hiding buttons. Files never leave the PC.
- **Later.** Review from the phone. Steps 1 to 3 don't need it.

### Discord and Telegram
- **Discord.** You paste a channel webhook link once. FrameAligner then posts the summary card when a run ends, and a short message if something fails. It's good for announcing to a server.
- **Telegram.** You make a bot with BotFather and paste its token. FrameAligner finds your chat when you message the bot once, then sends the same updates straight to your phone.
- **A test button** next to each sends *"FrameAligner can reach you"*.
- **Privacy.** Tokens and links are kept in FrameAligner's settings folder on the PC, never in a project folder or the GitHub repo. Only the summary picture and numbers are sent.
- **Later, the ambitious part.** Telegram commands: `/status`, `/pause`, `/resume`, `/stop`, `/cancelshutdown`, only from your own chat.

---

## Step 4 (1.5.0): Repeated openings and endings

The problem: 26 episodes give the same opening and ending 26 times, which tilts the dataset and wastes processing time. Today repeats are only removed within one video.

**Two layers:**

1. **Before sampling (saves time).** Use the audio to find sections that repeat across episodes (opening, ending, eyecatch, preview). Process each such section in one episode only, the first that has it, and skip it in the rest. That's roughly 3 of every 22 minutes not processed. The Sync page shows them as shaded bands, e.g. *"Opening: kept in ep 01, skipped in 25 others"*, and you can switch any band back on.
   - **Your chapter cutter (`chaptercut.py` 1.0.0) is the engine.** These parts come across almost unchanged:
     - the soundtrack fingerprint (24 sound bands, 10 per second)
     - the fast sliding match (`AudioIndex`)
     - finding repeats with no chapters to go on, then finding each copy's true start and end
     - telling openings from endings by their order
     - the picture check with frame fingerprints
   - **Three things change to fit FrameAligner:**
     - FrameAligner has one file per episode, while the cutter works on one long MKV. The fingerprints of all LR episodes are joined end to end with a short silence between them, so a repeat is found across episodes exactly as the cutter finds it within one file. A table maps each match back to its episode and time.
     - FrameAligner uses no outside programs, so the soundtrack and frames are read with the same built-in decoder it already uses instead of `ffmpeg`/`ffprobe`. `mkvmerge` isn't needed, because nothing is cut.
     - Only the repeat-finding part is used. Episode boundaries, cutting, `plan.json` and the HTML report stay in the cutter.
   - **Fingerprints are saved** in the project, so a second run doesn't decode the sound again.
   - **No sound track** in a video, or not enough repeats: this layer quietly does nothing for that video, and the export check below still catches repeats.
   - **Openings that change.** Some shows keep the music but redraw the opening later on. Before skipping a section, a few frames are compared with the copy that was kept. If the pictures differ, it counts as a new version and is kept too.
2. **At export (the safety net).** Frames that look the same across different videos, such as recaps, flashbacks and stock footage the audio misses, are found by their picture fingerprint. Only the sharpest copy is kept. The export report says how many repeats were left out.

---

## Step 5 (1.6.0): AI visual check

- **What you get.** An **AI check** job you can queue after alignment. It sends about 5% of kept pairs in each video (at least 10, at most 100) to a vision model running on your PC. A new **AI check** report page then shows:
  - each video's pass rate, so a bad episode stands out
  - a gallery of flagged pairs with the model's one-line reason, and **Quarantine** / **It's fine** buttons
  - where it agrees with FrameAligner's own checks and where it doesn't. Frames it flags that FrameAligner kept are the ones to look at first.
  - its result on the run summary
- **What the model sees.** One picture per pair: LR, HR and a difference map side by side, plus a close-up of the most detailed part. It must answer in a fixed form: *ok, misaligned, different picture, ghosting, warped, damaged* or *unsure*, with a confidence and a short reason.
- **Where it runs.**
  - Ollama on the same PC is the default. You type the model name yourself and FrameAligner doesn't recommend one, since the right model depends on your card.
  - Any OpenAI-style local server (LM Studio, vLLM) also works.
  - A cloud API could be added later, but it costs money and sends your frames off the PC, so it stays off unless you ask.
  - Qwen3-VL is a "thinking" model, so thinking is turned off for speed.
- **Time.** A few seconds per pair on a mid-range card, so about 500 pairs takes roughly 25 to 50 minutes. It runs as its own queue job so it doesn't fight alignment for graphics memory.
- **Honest limits.** Small vision models are good at obvious failures: warped frames, the wrong frame, credits in another font, missing objects, garbage frames. They are poor at sub-pixel shifts and light ghosting, which FrameAligner's own checks already measure better. So the report **advises and never quarantines by itself**, the same careful approach as earlier checks.
- **Proving it first.** Before relying on it, I'll run it on frames you've already reviewed, e.g. Sherlock Hound, and report how often it agrees with you. Letting it quarantine automatically is only worth considering after that.

---

## Decided (21 December 2026)

1. **Chapter cutter.** `chaptercut.py` 1.0.0 is the engine for step 4, adapted as described there.
2. **Discord and Telegram.** Both go into step 3.
3. **Vision model.** You type the model name. FrameAligner doesn't suggest or limit the choice.
4. **When the queue is done:** shut down, not sleep, with the 2-minute countdown.
