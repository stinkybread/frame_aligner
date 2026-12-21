"""Step 5 (v1.6.0): Advisory local VLM AI visual check, risk-stratified sampling, VRAM handoff."""

import json
import time

import cv2
import numpy as np
from conftest import picture

from framealigner import aicheck
from framealigner.aicheck import (
    build_ai_composite,
    load_ai_report,
    parse_vlm_response,
    run_ai_check_for_project,
    select_ai_sample,
)


def test_risk_stratified_sampling_balances_borderline_and_random():
    recs = [
        {
            "filename": f"ep1_{i:05d}.png",
            "status": "kept",
            "align": {"ncc_after": 0.72 if i <= 5 else 0.98},
            "qc": {"ghost_score": 0.22 if i <= 5 else 0.02, "misplaced_pct": 0.0, "content_score": 0.98},
        }
        for i in range(1, 101)
    ]
    picked = select_ai_sample(recs, fraction=0.10, min_n=10, max_n=100)
    assert len(picked) == 10
    borderline = [r["filename"] for r, why in picked if why == "borderline"]
    rand = [r["filename"] for r, why in picked if why == "random"]
    assert len(borderline) == 5 and len(rand) == 5
    # All 5 high-risk frames (1..5) must be in the borderline half
    assert set(borderline) == {f"ep1_{i:05d}.png" for i in range(1, 6)}


def test_risk_score_handles_real_dict_content_score():
    """Regression: real QC records store content_score as a dict, not a float."""
    recs = [
        {
            "filename": "ep1_00001.png",
            "status": "kept",
            "align": {"ncc_after": 0.94},
            "qc": {
                "ghost_score": 0.05,
                "misplaced_pct": 1.2,
                "content_score": {"moved": 2, "far_off": 15, "only_lr": 30, "only_hr": 20, "density": 14.5},
            },
        },
        {
            "filename": "ep1_00002.png",
            "status": "kept",
            "align": {"ncc_after": 0.98},
            "qc": {
                "ghost_score": 0.01,
                "misplaced_pct": 0.0,
                "content_score": {"moved": 0, "far_off": 0, "only_lr": 0, "only_hr": 0, "density": 0.0},
            },
        },
        {
            "filename": "ep1_00003.png",
            "status": "kept",
            "align": None,
            "qc": None,
        },
    ]
    picked = select_ai_sample(recs, fraction=0.5, min_n=2, max_n=2)
    assert len(picked) == 2
    # The frame with moved=2, density=14.5 must be ranked first as borderline
    assert picked[0][0]["filename"] == "ep1_00001.png" and picked[0][1] == "borderline"


def test_composite_image_and_defensive_vlm_parsing():
    hr = picture(320, 240, seed=11)
    lr = cv2.resize(hr, (160, 120), interpolation=cv2.INTER_AREA)
    jpg = build_ai_composite(lr, hr)
    im = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
    assert im is not None and im.shape[1] == 960 and im.shape[0] >= 360

    assert parse_vlm_response('{"verdict": "misaligned", "confidence": 0.85, "reason": "Character shifted left."}') == {
        "verdict": "misaligned",
        "confidence": 0.85,
        "reason": "Character shifted left.",
    }
    fenced = '```json\n{"verdict": "different_picture", "confidence": 0.9, "reason": "Different credits."}\n```'
    assert parse_vlm_response(fenced)["verdict"] == "different_picture"
    assert parse_vlm_response("not json at all")["verdict"] == "unsure"


def test_ai_check_end_to_end_advisory_and_vram_handoff(make_project, client, monkeypatch):
    ws, cfg = make_project(videos=("ep1",), frames=6, scale=2, size=128)
    calls = []
    unloaded_raft = []

    monkeypatch.setattr(aicheck, "unload_raft_model", lambda: unloaded_raft.append(True))

    def fake_http_json(url, payload=None, timeout=15.0):
        calls.append((url, payload))
        if url.endswith("/api/generate"):
            return {"done": True}
        # Flag the 1st frame, pass the rest
        idx = sum(1 for u, _ in calls if u.endswith("/api/chat"))
        if idx == 1:
            ans = {"verdict": "different_picture", "confidence": 0.92, "reason": "Credits text differs between LR and HR."}
        else:
            ans = {"verdict": "ok", "confidence": 0.96, "reason": "Matches cleanly."}
        return {"message": {"content": json.dumps(ans)}}

    monkeypatch.setattr(aicheck, "_http_json", fake_http_json)

    # Save settings via API (user supplies their own model name)
    r = client.post("/api/ai/settings", json={"provider": "ollama", "endpoint": "http://127.0.0.1:11434", "model": "my-vision-model", "min_per_video": 4, "max_per_video": 6})
    assert r.status_code == 200 and r.json()["model"] == "my-vision-model"

    # Enqueue AI check job via API
    r = client.post("/api/jobs/ai-check", json={"config": cfg.model_dump()})
    assert r.status_code == 200 and r.json()["job_type"] == "ai_check"

    # Wait for background job to finish
    deadline = time.time() + 15.0
    while time.time() < deadline:
        q = client.get("/api/queue").json()
        if q["items"] and q["items"][0]["state"] in ("done", "failed"):
            break
        time.sleep(0.05)
    assert q["items"][0]["state"] == "done"

    # Verify RAFT VRAM was released, Ollama got think=False + format schema, and Ollama keep_alive=0 unload ran
    assert unloaded_raft == [True]
    chat_calls = [p for u, p in calls if u.endswith("/api/chat")]
    unload_calls = [p for u, p in calls if u.endswith("/api/generate")]
    assert len(chat_calls) == 4
    assert all(p.get("think") is False and "format" in p for p in chat_calls)
    assert len(unload_calls) == 1 and unload_calls[0].get("keep_alive") == 0

    # Strictly advisory: all 6 frames are STILL kept until the user acts
    assert len(ws.kept_records("ep1")) == 6

    rep = client.get("/api/projects/ai-check", params={"output_dir": str(ws.root)}).json()["report"]
    assert rep["checked"] == 4 and rep["flagged"] == 1
    flagged_item = next(it for it in rep["items"] if it["flagged"])

    # User clicks Quarantine -> moves frame to quarantine and updates report
    res = client.post("/api/projects/ai-check/resolve", json={
        "output_dir": str(ws.root),
        "pair_name": flagged_item["pair_name"],
        "filename": flagged_item["filename"],
        "action": "quarantine",
    })
    assert res.status_code == 200
    assert len(ws.kept_records("ep1")) == 5
    updated = next(it for it in load_ai_report(ws)["items"] if it["filename"] == flagged_item["filename"])
    assert updated["resolution"] == "quarantined"


def test_ai_check_live_item_callback_and_summary_samples(make_project, monkeypatch):
    """v1.6.4: item_cb streams live counters & write_run_summary saves sample model notes."""
    from framealigner.summary import write_run_summary

    ws, cfg = make_project(videos=("ep1",), frames=5, scale=2, size=128)
    monkeypatch.setattr(aicheck, "unload_raft_model", lambda: None)

    n_chat = 0

    def fake_http_json(url, payload=None, timeout=15.0):
        nonlocal n_chat
        if url.endswith("/api/generate"):
            return {"done": True}
        n_chat += 1
        if n_chat == 2:
            ans = {"verdict": "misaligned", "confidence": 0.88, "reason": "Subtle horizontal shift on background."}
        else:
            ans = {"verdict": "ok", "confidence": 0.97, "reason": f"Frame {n_chat} aligns cleanly."}
        return {"message": {"content": json.dumps(ans)}}

    monkeypatch.setattr(aicheck, "_http_json", fake_http_json)

    streamed = []
    settings = {
        **aicheck.load_ai_settings(),
        "provider": "ollama",
        "endpoint": "http://127.0.0.1:11434",
        "model": "qwen2.5vl:7b",
        "sample_fraction": 0.2,
        "min_per_video": 4,
        "max_per_video": 5,
    }
    report = run_ai_check_for_project(
        ws,
        cfg.pairs,
        settings=settings,
        item_cb=lambda entry, stats: streamed.append((entry, dict(stats))),
    )
    assert report["checked"] == 4 and report["flagged"] == 1
    assert len(streamed) == 4
    assert [st["checked"] for _, st in streamed] == [1, 2, 3, 4]
    assert streamed[-1][1] == {"checked": 4, "ok": 3, "flagged": 1, "errors": 0, "total": 4}

    info = write_run_summary(ws, "ai_check", report, elapsed_sec=12.4)
    assert info["ai_model"] == "qwen2.5vl:7b"
    assert len(info["ai_samples"]) == 4
    # Flagged item comes first, followed by ok items with model comments
    assert info["ai_samples"][0]["flagged"] is True
    assert "horizontal shift" in info["ai_samples"][0]["reason"]
    assert any(not s["flagged"] and "aligns cleanly" in s["reason"] for s in info["ai_samples"])

    md = (ws.root / "summary.md").read_text(encoding="utf-8")
    assert "## Sample AI Check Notes" in md
    assert "Subtle horizontal shift on background." in md
