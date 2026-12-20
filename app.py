#!/usr/bin/env python3
"""
FrameAligner Studio — Single-Command Launcher.

Usage:
    python app.py
    python app.py --port 8765 --no-browser
"""

import argparse
import os
import threading
import time
import webbrowser

import uvicorn


def main():
    parser = argparse.ArgumentParser(description="Launch FrameAligner Local Web Studio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    # The server only answers on this address; see server/access.py
    os.environ["FRAMEALIGNER_HOST"] = args.host
    shown = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{shown}:{args.port}"
    print(f"\n  FrameAligner Studio running at {url}\n")

    if not args.no_browser:
        def _open():
            time.sleep(1.2)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    uvicorn.run("server.api:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
