"""Step 2 (v1.3.0): User presets, cached mosaic thumbnails, project covers, and run summaries."""

import cv2
import numpy as np

from framealigner.config import PipelineConfig
from framealigner.presets import (
    delete_user_preset,
    export_preset_payload,
    import_preset_payload,
    list_all_presets,
    rename_user_preset,
    save_user_preset,
)
from framealigner.summary import auto_update_cover, get_or_build_thumb, set_project_cover, write_run_summary


def test_user_presets_lifecycle_and_share(client):
    cfg = PipelineConfig()
    cfg.align.scale = 4
    cfg.align.flow_method = "none"
    cfg.project_name = "ShouldNotLeak"
    cfg.output_dir = "/secret/path"

    # Create via API
    r = client.post("/api/presets/save", json={"name": "LaserDisc Stretched", "description": "NTSC 4x", "config": cfg.model_dump()})
    assert r.status_code == 200
    d = r.json()
    key = d["key"]
    assert d["preset"]["custom"] is True
    assert d["preset"]["config"]["align"]["scale"] == 4
    assert "project_name" not in d["preset"]["config"]
    assert "output_dir" not in d["preset"]["config"]
    assert key in client.get("/api/presets").json()

    # Rename via API
    r = client.post("/api/presets/rename", json={"key": key, "name": "LD NTSC Clean"})
    assert r.status_code == 200 and r.json()["preset"]["label"] == "LD NTSC Clean"

    # Export and re-import under a new name
    exported = client.get("/api/presets/export", params={"key": key}).json()
    assert exported["format"] == "framealigner-preset"
    imp = client.post("/api/presets/import", json={"payload": exported, "name": "Friend Preset"}).json()
    assert imp["preset"]["label"] == "Friend Preset"
    assert imp["preset"]["config"]["align"]["scale"] == 4

    # Built-in presets cannot be deleted
    assert client.post("/api/presets/delete", json={"key": "anime_ld_bd"}).status_code == 400

    # Custom presets can be deleted
    assert client.post("/api/presets/delete", json={"key": key}).status_code == 200
    assert key not in client.get("/api/presets").json()


def test_cached_thumb_and_project_covers(make_project, client):
    ws, cfg = make_project(videos=("ep1",), frames=6, scale=2, size=128)

    # Thumbnail endpoint builds and caches a tiny JPEG
    r = client.get("/api/preview/thumb", params={"output_dir": str(ws.root), "pair_name": "ep1", "filename": "ep1_00001.png"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    im = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
    assert im is not None and im.shape[1] <= 240
    assert (ws.cache_dir / "thumbs" / "ep1" / "ep1_00001.jpg").is_file()

    # Auto cover picks sharpest kept frame
    dst = auto_update_cover(ws)
    assert dst is not None and (ws.root / "cover.jpg").is_file()
    r = client.get("/api/projects/cover", params={"path": str(ws.root)})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"

    # Manual cover sticks and is not overwritten by auto_update_cover
    r = client.post("/api/projects/cover", json={"output_dir": str(ws.root), "pair_name": "ep1", "filename": "ep1_00003.png"})
    assert r.status_code == 200
    before = (ws.root / "cover.jpg").read_bytes()
    auto_update_cover(ws, preferred=("ep1", "ep1_00001.png"), from_export=True)
    assert (ws.root / "cover.jpg").read_bytes() == before

    # Project listing advertises has_cover
    listed = client.get("/api/projects").json()["projects"]
    found = [p for p in listed if p["name"] == "Show"]
    assert found and found[0]["has_cover"] is True


def test_run_summary_creates_png_md_and_history(make_project, client):
    ws, cfg = make_project(videos=("ep1",), frames=6, scale=2, size=128)
    result = {
        "pairs": [{"pair_id": "id_ep1", "pair_name": "ep1", "records": {"kept": 6, "quarantined": 1}}],
        "failed": [{"name": "ep2", "error": "broken file"}],
        "export": {"kept_after_ranking": 5, "tiles_created": 20, "export_dir": str(ws.root / "EXPORT_DATASET")},
    }
    info = write_run_summary(ws, "pipeline", result, elapsed_sec=125.0)
    assert (ws.root / "summary.png").is_file()
    assert (ws.root / "summary.md").is_file()
    assert (ws.root / "summaries" / info["image_file"]).is_file()
    md = (ws.root / "summary.md").read_text(encoding="utf-8")
    assert "ep2" in md and "20" in md

    # API serves metadata and image
    meta = client.get("/api/projects/summary", params={"output_dir": str(ws.root)}).json()
    assert meta["latest"]["id"] == info["id"] and meta["has_image"] is True
    img_r = client.get("/api/projects/summary/image", params={"output_dir": str(ws.root)})
    assert img_r.status_code == 200 and img_r.headers["content-type"] == "image/png"
