# 18 AI visual check (local vision model audit)

21 December 2026, version 1.6.0. This is step 5 of the [plan for 1.2 to 1.6](../plan-1.2.md).
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

## Advisory AI check on your own PC

- A new **AI check** step sits in the top navigation bar.
- Queue an **AI visual check** job after alignment: it runs as its own job in the queue so it never competes with RAFT for graphics memory.
- **Smart risk-stratified sampling:** Inspects about 5% of kept pairs per video (at least 10, at most 100 by default), splitting the budget half on the most borderline kept frames (lowest alignment score, highest ghosting or misplaced-area score) and half evenly across the rest.
- **4-panel inspection image:** Each pair is sent as one clean composite showing LR, HR, an enhanced difference map, and a close-up zoom of the highest-detail patch.
- **Your choice of local model:**
  - Works with **Ollama** on your PC by default (disabling slow reasoning with `think: false` for thinking models such as Qwen3-VL and enforcing a structured JSON verdict schema), or any **OpenAI-compatible** local server (LM Studio, vLLM, llama.cpp).
  - You type the model name yourself (or pick from the models your local server already has installed after clicking **Test server**). FrameAligner never recommends or locks you into one model.
- **Explicit GPU memory handoff:** Unloads RAFT from GPU VRAM before starting the AI check, and asks Ollama to unload the vision model (`keep_alive: 0`) as soon as the check finishes so the next queued alignment job has full VRAM.
- **Strictly advisory:** AI check never quarantines a frame by itself. The report shows:
  - each video's pass rate sorted lowest-first so a bad episode stands out immediately
  - overall agreement against FrameAligner's own checks
  - a gallery of flagged pairs with the model's verdict (`misaligned`, `different_picture`, `ghosting`, `warped`, `damaged`, or `unsure`), confidence, one-line reason, and one-click **Quarantine** or **It's fine** buttons
  - AI check pass rate included on the Run Summary card (`summary.png` and `summary.md`).

**Main files:** `framealigner/aicheck.py`, `framealigner/aligner.py`, `framealigner/summary.py`, `server/jobqueue.py`, `server/api.py`, `web/src/components/AiCheckView.jsx`, `web/src/App.jsx`, `tests/test_v16.py`
