"""
End-to-end FastAPI + ProjectWorkspace + Real-Akira integration test.
Verifies SPA serving, REST endpoints, folder scan, sync preview, alignment,
quarantine toggle, live color preview, and dataset export (with cleanup).
"""

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from framealigner.config import (
    AlignConfig,
    ColorConfig,
    CurationConfig,
    PipelineConfig,
    PreprocessConfig,
    QCConfig,
    SamplingConfig,
    SyncConfig,
    VideoPairSpec,
)
from framealigner.curation import export_dataset
from framealigner.pipeline import ProjectWorkspace, run_align_for_pair, run_sync_for_pair
from server.api import app


def main():
    client = TestClient(app)

    # 1. Verify SPA & system endpoints
    r = client.get("/")
    assert r.status_code == 200 and "FrameAligner Studio" in r.text, f"SPA failed: {r.status_code}"
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["pyav"], f"Health failed: {h}"
    p = client.get("/api/presets").json()
    assert len(p) >= 5, f"Presets failed: {list(p.keys())}"
    print(f"[PASS] API & SPA live: GPU={h['gpu']} PyAV={h['pyav']} OpenCV={h['opencv']} Presets={len(p)}")

    # 2. Verify folder scan on real Akira dataset
    lr_dir = Path(r"F:\Laserdisc Datasets\LR")
    hr_dir = Path(r"F:\Laserdisc Datasets\HR")
    if not lr_dir.is_dir() or not hr_dir.is_dir():
        print("Akira dataset missing, skipping live video API test.")
        return

    scan = client.post("/api/scan-folders", json={"lr_folder": str(lr_dir), "hr_folder": str(hr_dir)})
    assert scan.status_code == 200
    pairs = scan.json()["pairs"]
    assert len(pairs) >= 1 and pairs[0]["name"].lower() == "akira"
    print(f"[PASS] Auto-pair folder scan: found {[x['name'] for x in pairs]}")

    # 3. Full end-to-end run on a 60s Akira slice through ProjectWorkspace & API preview routes
    tmp = Path(tempfile.mkdtemp(prefix="fa_e2e_"))
    try:
        ws = ProjectWorkspace(tmp)
        pair = VideoPairSpec(
            id="akira_slice",
            name="akira_slice",
            lr_path=str(lr_dir / "akira.mkv"),
            hr_path=str(hr_dir / "akira.mkv"),
            lr_start=3880.0,
            lr_end=3940.0,
            hr_start=3865.0,
            hr_end=3945.0,
        )
        cfg = PipelineConfig(
            project_name="E2E Test",
            output_dir=str(tmp),
            pairs=[pair],
            preprocess=PreprocessConfig(deinterlace_mode="none", crop_black_borders=True),
            sync=SyncConfig(mode="fast", probe_count=6, enable_mutual_fov=True, spatial_samples=6),
            sampling=SamplingConfig(mode="scene", scene_threshold=0.20, max_frames_per_pair=5),
            align=AlignConfig(scale=2, mode="warp_hr", flow_method="dis"),
            qc=QCConfig(enable_ghost_check=True, ghost_quarantine=True),
            color=ColorConfig(enable_variants=True, variants=["HR", "LR_HRColor"], method="coupled_regrade"),
            curation=CurationConfig(
                naming_scheme="prefixed",
                enable_quality_ranking=True,
                keep_fraction=0.8,
                enable_tiling=True,
                tile_mode="sharpness_nms",
                hr_tile_size=256,
                tile_max_per_image=2,
                create_validation_set=True,
                val_size=2,
            ),
        )
        ws.save_config(cfg)

        sync_data = run_sync_for_pair(ws, pair, cfg)
        assert sync_data["solution"]["ok"], f"Slice sync failed: {sync_data}"

        # Sync preview endpoint
        sp = client.get("/api/preview/sync", params={"output_dir": str(tmp), "pair_id": pair.id, "t_lr": 3900.0, "mode": "overlay"})
        assert sp.status_code == 200 and len(sp.content) > 2000

        # Align + QC + Color variants
        summary = run_align_for_pair(ws, pair, cfg)
        assert summary["counts"]["aligned"] >= 3, f"Expected >=3 aligned pairs: {summary}"

        # Records & Aligned preview endpoints (lr, hr, overlay, diff, ghost)
        recs = client.get(f"/api/pairs/{pair.name}/records", params={"output_dir": str(tmp)}).json()["records"]
        ok_rec = next(r for r in recs if r["status"] in ("kept", "quarantined"))
        fname = ok_rec["filename"]
        for view in ("lr", "hr", "overlay", "diff", "ghost", "variant:LR_HRColor"):
            pv = client.get("/api/preview/aligned", params={"output_dir": str(tmp), "pair_name": pair.name, "filename": fname, "view": view})
            assert pv.status_code == 200 and len(pv.content) > 1000, f"Preview {view} failed"

        # Live color grade preview endpoint
        cp = client.post("/api/preview/color-live", json={
            "output_dir": str(tmp),
            "pair_name": pair.name,
            "filename": fname,
            "variant": "LR_HRColor",
            "color": cfg.color.model_dump(),
        })
        assert cp.status_code == 200 and cp.json()["image_data_url"].startswith("data:image/jpeg;base64,")
        rep = cp.json()["report"]
        print(f"[PASS] Live Color Preview on real Akira: delta {rep['delta_before']} -> {rep['delta_after']} ({rep['tier']})")

        # Reversible quarantine toggle (toggle to opposite state, then back)
        orig_kept = (ok_rec["status"] == "kept")
        t1 = client.post(f"/api/pairs/{pair.name}/quarantine", json={"output_dir": str(tmp), "filename": fname, "quarantine": orig_kept})
        assert t1.status_code == 200 and t1.json()["ok"], f"Toggle 1 failed: {t1.json()}"
        t2 = client.post(f"/api/pairs/{pair.name}/quarantine", json={"output_dir": str(tmp), "filename": fname, "quarantine": not orig_kept})
        assert t2.status_code == 200 and t2.json()["ok"], f"Toggle 2 failed: {t2.json()}"

        # Ensure at least 2 pairs are in aligned/ for export test (restore all if ghost QC quarantined some)
        client.post(f"/api/pairs/{pair.name}/restore-all", json={"path": str(tmp)})

        # Full curated export
        exp_dir = tmp / "EXPORT"
        exp = export_dataset([(pair.name, ws.aligned_dir(pair.name))], exp_dir, cfg.align.scale, cfg.curation)
        assert exp.kept_after_ranking >= 2 and exp.tiles_created >= 2 and Path(exp.manifest_path).exists()
        print(f"[PASS] Real Akira E2E pipeline + API + export: aligned={summary['counts']}, exported={exp.to_dict()}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\nALL END-TO-END TESTS PASSED!")


if __name__ == "__main__":
    main()
