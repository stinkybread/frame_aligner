"""Step 3 (v1.4.0): Phone watch & control security, scannable QR codes, Discord & Telegram."""

import json
import cv2
import numpy as np
from fastapi.testclient import TestClient

from server import messengers
from server.api import app
from server.qr import encode_qr_matrix, qr_svg
from server.remote import PAIR_COOKIE, remote_manager


def test_qr_code_is_genuinely_scannable():
    url = "http://192.168.1.42:8765/"
    mat = encode_qr_matrix(url)
    n = len(mat)
    quiet = 4
    scale = 8
    img = np.full(((n + 2 * quiet) * scale, (n + 2 * quiet) * scale), 255, dtype=np.uint8)
    for r, row in enumerate(mat):
        for c, v in enumerate(row):
            if v:
                y0, x0 = (r + quiet) * scale, (c + quiet) * scale
                img[y0:y0 + scale, x0:x0 + scale] = 0
    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
    assert decoded == url
    svg = qr_svg(url)
    assert svg.startswith("<svg") and svg.endswith("</svg>")


def test_remote_phone_security_boundary(monkeypatch):
    monkeypatch.setenv("FRAMEALIGNER_HOST", "0.0.0.0")
    pc = TestClient(app, base_url="http://127.0.0.1:8765", raise_server_exceptions=False)
    phone = TestClient(app, base_url="http://192.168.1.10:8765", client=("192.168.1.50", 54321), raise_server_exceptions=False)

    # PC sees settings + pairing code; phone sees is_remote=True, paired=False
    pc_settings = pc.get("/api/remote/settings").json()
    code = pc_settings["pairing"]["code"]
    assert len(code) == 6 and pc_settings["qr_svg"].startswith("<svg")

    st = phone.get("/api/remote/status").json()
    assert st["is_remote"] is True and st["paired"] is False

    # Unpaired phone is refused on API and WebSocket
    assert phone.get("/api/queue").status_code == 401
    assert phone.post("/api/jobs/pause").status_code == 401
    try:
        with phone.websocket_connect("ws://192.168.1.10:8765/ws"):
            assert False, "Unpaired phone must not open WebSocket"
    except Exception:
        pass

    # 5 wrong attempts invalidate the code
    for _ in range(5):
        assert phone.post("/api/remote/pair", json={"code": "000000" if code != "000000" else "999999"}).status_code == 401
    assert phone.post("/api/remote/pair", json={"code": code}).status_code == 401

    # Fresh code pairs the phone and sets HttpOnly cookie
    fresh = pc.post("/api/remote/code").json()["code"]
    r = phone.post("/api/remote/pair", json={"code": fresh, "device_name": "TestPhone"})
    assert r.status_code == 200 and r.json()["paired"] is True
    assert PAIR_COOKIE in r.cookies

    # Paired phone can watch and pause/resume/cancel shutdown
    assert phone.get("/api/remote/status").json()["paired"] is True
    assert phone.get("/api/queue").status_code == 200
    assert phone.get("/api/health").status_code == 200
    assert phone.post("/api/jobs/pause").status_code == 200
    assert phone.post("/api/jobs/resume").status_code == 200
    assert phone.post("/api/shutdown/cancel").status_code == 200

    # Paired phone can open WebSocket
    with phone.websocket_connect("ws://192.168.1.10:8765/ws") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"

    # Paired phone is STRICTLY refused (403) on every PC-only action
    for method, url, payload in (
        ("GET", "/api/projects", None),
        ("GET", "/api/remote/settings", None),
        ("POST", "/api/browse", {"mode": "folder"}),
        ("POST", "/api/open-folder", {"path": "."}),
        ("POST", "/api/projects/delete", {"path": "x"}),
        ("POST", "/api/queue/shutdown", {"on": True}),
        ("POST", "/api/presets/save", {"name": "x", "config": {}}),
    ):
        resp = phone.request(method, url, json=payload)
        assert resp.status_code == 403, f"{method} {url} should be 403 for remote phone, got {resp.status_code}"

    # Revoking from PC disconnects the phone immediately
    assert pc.post("/api/remote/revoke").json()["revoked"] == 1
    assert phone.get("/api/queue").status_code == 401


def test_discord_and_telegram_payloads(tmp_path, monkeypatch):
    sent = []

    def fake_post(url, body, content_type, timeout=10.0):
        sent.append((url, content_type, body))
        return True, "ok"

    monkeypatch.setattr(messengers, "_http_post", fake_post)
    img = tmp_path / "summary.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    ok, _ = messengers.send_discord("https://discord.example/hook", "Done", "All clear.", image_path=img)
    assert ok and "multipart/form-data" in sent[-1][1] and b"summary.png" in sent[-1][2]

    ok, _ = messengers.send_telegram("123:ABC", "999", "Done", "All clear.", image_path=img)
    assert ok and sent[-1][0].endswith("/bot123:ABC/sendPhoto") and b"summary.png" in sent[-1][2]

    ok, _ = messengers.send_telegram("123:ABC", "999", "Test", "FrameAligner can reach you.")
    assert ok and sent[-1][0].endswith("/bot123:ABC/sendMessage")
    assert json.loads(sent[-1][2].decode())["chat_id"] == "999"
