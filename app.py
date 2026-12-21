#!/usr/bin/env python3
"""
FrameAligner launcher.

    python app.py
    python app.py --port 9000 --no-browser
"""

import argparse
import json
import os
import socket
import threading
import time
import urllib.request
import webbrowser

import uvicorn

PORT = 8765


def already_running(host: str, port: int) -> bool:
    """Is FrameAligner itself answering there?"""
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=2) as r:
            return "job" in json.load(r)
    except (OSError, ValueError):
        return False


def is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as s:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows otherwise lets two programs share a port
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def open_when_ready(url: str, host: str, port: int) -> None:
    """The first start can take a while, so wait for an answer instead of showing an error page."""
    for _ in range(240):
        if already_running(host, port):
            webbrowser.open(url)
            return
        time.sleep(0.5)


def main():
    from server.remote import detect_lan_ip, read_allow_remote_flag

    parser = argparse.ArgumentParser(description="Start FrameAligner")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None, help=f"default: {PORT}, or the next free one")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    host = args.host if args.host is not None else ("0.0.0.0" if read_allow_remote_flag() else "127.0.0.1")

    # The server only answers on this address; see server/access.py
    os.environ["FRAMEALIGNER_HOST"] = host
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host

    port = args.port
    if port is None:
        if already_running(shown, PORT):
            print("\n  FrameAligner is already running. Opening its page.\n")
            if not args.no_browser:
                webbrowser.open(f"http://{shown}:{PORT}")
            return
        port = next((p for p in range(PORT, PORT + 20) if is_free(host, p)), PORT)

    os.environ["FRAMEALIGNER_PORT"] = str(port)
    url = f"http://{shown}:{port}"
    extra = f"  Watch from your phone at http://{detect_lan_ip()}:{port}\n" if host in ("0.0.0.0", "::") else ""
    print(f"\n  FrameAligner is running at {url}\n{extra}  Keep this window open while you use it. Close it to stop.\n", flush=True)
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(url, shown, port), daemon=True).start()
    uvicorn.run("server.api:app", host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
