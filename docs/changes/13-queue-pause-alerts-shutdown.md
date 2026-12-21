# 13 Queue, pause, time left, alerts and shutdown

21 December 2026, version 1.2.0. This is step 1 of the [plan for 1.2 to 1.6](../plan-1.2.md).
**Owner:** Claude (with Vaibhav Bhat)

## One queue for every project

- **Run full pipeline**, **Align only** and **Export dataset** now put a job in a queue. If nothing else is running, it starts straight away, the same as before.
- While something runs, in this project or any other, those buttons read **Add to queue** (and **Queue align only**, **Add export to queue**). Line up *Sherlock Hound*, then *Angel Cop*, then an export, and walk away. They run one after another.
- The **Queue** card on the Queue page lists every job from every project:
  - what each one is and how many videos it covers
  - how far the running one has got
  - when finished ones ended, how long they took, frames kept and pairs exported, or why one failed
  - **Move up** and **Remove** for jobs still waiting, and **Clear finished**
- The queue is kept on the PC, in `.framealigner_queue.json` in your user folder next to the list of recent projects. It survives a closed browser and a restart.
- Settings are read when a job **starts**, so changes made while it waits are used.
- Adding the same job twice while it waits keeps one copy.
- Deleting a project takes its waiting jobs out of the queue.
- **Sync** and **Find LR/HR differences** are quick and still run on their own. They wait if the queue is busy.

## Stop and Pause

- **Pause** sits next to the red Stop button. The run holds at its next step and **Resume** carries on from that exact frame. Time spent paused doesn't count towards time taken or time left. While paused, memory on the graphics card stays in use; Stop frees it.
- **Stop this run** stops the running job and puts the rest of the queue **on hold**, because Stop means stop, not "skip to the next one". **Start the queue** lets the held jobs carry on.
- If you start something new while the queue is on hold, that one job runs straight away. The held ones stay held.

## Carrying on after FrameAligner closed

If FrameAligner closes partway through a queued job (power cut, Windows update, a crash), the next time it opens it says so at the top of every page:

> FrameAligner closed while it was working on **Sherlock Hound (full pipeline)**. Carry on from the last saved frame?

- **Carry on** skips the videos that had finished. The video that was cut short continues just after its last saved frame, and the frames it already had stay where they are. They are **not** moved to `previous`.
- The frames picked after carrying on are exactly the ones an unbroken run would have picked. A test checks this frame for frame.
- **Take it off the queue** leaves things as they are.

## Time left

On the Queue page, under what's running: *About 40 min left, done around 3:25 pm*. The Queue card adds when **everything** queued should be done.

- Within a job, the estimate comes from how far it has got and how long that took.
- For jobs that haven't started, FrameAligner measures how many minutes of video each covers and uses how fast that kind of job has gone before. It remembers those speeds between runs, so estimates improve with use.
- For the first minute or so it says *Working out time left* rather than guessing.

## Alerts

With **Alert when done** on (the default), when a queued job finishes or fails:

- a short two-note chime plays in the page, the same ding as before, now also when the music is off
- a **Windows notification** appears, sent by FrameAligner itself, so it shows even with the browser minimised or closed. Windows lists it as coming from Windows PowerShell, which every Windows PC has, so nothing new is installed.
- the browser tab title says **Done** or **Failed** until you look at it

While running, the tab title shows progress and the video, for example `62% · ep14 · FrameAligner`, or `Paused`.

**Try it** next to the switch sends a sample alert.

A run you stopped yourself gives no alert.

## Shut down the PC when the queue is done

- A switch on the Queue card: **Shut down the PC when the queue is done**. It is **off every time FrameAligner starts**, and switches itself off after one shutdown.
- When the last job ends, Windows is asked to shut down in **2 minutes**. A red bar on every page counts down, with **Cancel shutdown**.
- Windows keeps that countdown itself, so the shutdown happens even if FrameAligner closes in the meantime.
- It shuts down even if some videos failed, since failures are skipped as always and listed in the alert. It does **not** shut down if you pressed Stop.
- Adding a job during the countdown cancels the shutdown, because the PC is still wanted.

## Music

The elevator music now keeps playing while one queued job hands over to the next, instead of stopping and starting again.

## How it was checked

- 16 new tests in `tests/test_queue.py`. They cover:
  - jobs from two projects running in turn, reordering, removing, and the same job added twice
  - Stop holding the queue, and a new job jumping a held queue
  - a job that can't start being marked failed so the next one runs
  - pausing (nothing happens while paused, and pause time isn't counted), and stopping while paused
  - a queue file left by a closed FrameAligner coming back as "interrupted" and carrying on
  - time left learning from finished jobs
  - shutdown only at the end of the whole queue, never after Stop, and cancelled by new work
  - the wording of alerts, with escaping for the Windows notification
  - a real video stopped halfway, then carried on: the same frames as an unbroken run, nothing overwritten, nothing moved to `previous`
  - the queue through the same API the page uses
- Browser walkthrough with two projects:
  - queue one behind the other, pause, resume, time left, both done, the done alert
  - FrameAligner killed partway through a video and started again, then **Carry on**
  - the shutdown countdown and **Cancel shutdown**, with Windows' commands recorded instead of run
- **Not checked on a real Windows PC:** the Windows notification and the `shutdown` command were only checked as the exact commands FrameAligner sends. Press **Try it** to see the notification on yours.

**Main files:** `server/jobqueue.py` (new), `server/notify.py` (new), `server/runner.py`, `server/api.py`, `framealigner/pipeline.py`, `framealigner/sampler.py`, `web/src/components/QueueParts.jsx` (new), `web/src/components/RunView.jsx`, `web/src/App.jsx`, `web/src/queue.js` (new), `web/src/useMusic.js`
