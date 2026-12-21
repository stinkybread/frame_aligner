# 16 Phone watch & control, Discord and Telegram

21 December 2026, version 1.4.0. This is step 3 of the [plan for 1.2 to 1.6](../plan-1.2.md).
**Owner:** Antigravity (Google DeepMind), with Vaibhav Bhat.

## Watch and control from your phone

- A new **Phone & alerts** button at the top right opens the remote settings modal.
- Switching on **Let other devices watch** tells FrameAligner to listen on your local network (`0.0.0.0`) the next time it starts (including from `Start FrameAligner.bat`), and prints the network address in the launcher window.
- Scanning the built-in QR code (or opening the network URL) on your phone opens a slim, mobile-friendly **Watch & control** screen.
- **6-digit pairing code:** The first time a phone connects, it asks for the 6-digit code shown on the PC. Codes expire after 5 minutes, rotate automatically after 5 wrong guesses, and set a secure `HttpOnly; SameSite=Strict` cookie once paired. You can disconnect all paired devices at any time from the PC.
- **Strict PC-only security boundary:** Enforced on the server itself (not just hidden buttons) for both HTTP and WebSocket connections:
  - **Allowed from a paired phone:** live queue, progress, time left, live frame mosaic, latest run summary, Pause, Resume, Stop, and Cancel shutdown.
  - **PC-only (refused with 403 from other devices):** browsing folders, opening folders, creating/deleting projects, changing settings/presets, editing the queue, arming shutdown, reviewing/quarantining frames, and exporting.

## Discord and Telegram alerts

- **Discord:** Paste a channel webhook URL and flip it on. When a queued job ends or fails, FrameAligner posts the run summary picture (`summary.png`) and counts to your channel.
- **Telegram:** Paste a bot token from `@BotFather`, send your bot a quick message, and click **Find chat**—FrameAligner finds your chat ID automatically and sends summary photos and alerts straight to your phone.
- Both include a **Test** button (*"FrameAligner can reach you"*).
- All tokens, webhook URLs, and paired device sessions stay in `.framealigner_remote.json` in your user folder—never inside a project folder or git repository.
- Alerts dispatch on a background thread with a 10-second timeout so an offline internet connection never stalls the queue, while waiting up to 5 seconds before an armed shutdown so your phone gets the message first.

**Main files:** `app.py`, `server/access.py`, `server/remote.py`, `server/qr.py`, `server/messengers.py`, `server/jobqueue.py`, `server/api.py`, `web/src/components/RemoteModal.jsx`, `web/src/components/RemoteView.jsx`, `web/src/App.jsx`, `tests/test_v14.py`
