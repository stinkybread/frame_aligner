"""Project files, frame records, and who is allowed to ask the app to do things."""

import json
import re
import threading

import pytest
from conftest import ROOT, names, picture

from framealigner import workspace
from framealigner.config import PipelineConfig, SyncConfig, VideoPairSpec, get_presets
from framealigner.sync import SyncSolution
from framealigner.utils import imwrite_image
from framealigner.video import VideoInfo
from framealigner.workspace import ProjectWorkspace, is_plain_name
from server.api import runner


def test_quick_quarantines_all_count(make_project):
    ws, _ = make_project(frames=24)
    errors = []

    def work(name):
        try:
            ws.set_quarantined("ep1", [name], True)
        except Exception as exc:
            errors.append(exc)
    threads = [threading.Thread(target=work, args=(r["filename"],)) for r in ws.load_records("ep1")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert {r["status"] for r in ws.load_records("ep1")} == {"quarantined"}
    assert len(names(ws.quarantine_dir("ep1") / "LR")) == 24


def test_frames_set_aside_during_a_run_stay_set_aside(make_project):
    ws, _ = make_project(frames=2)
    ws.set_quarantined("ep1", ["ep1_00001.png"], True)
    ws.update_records("ep1", lambda recs: recs.append({"filename": "ep1_00003.png", "status": "kept"}))
    assert [r["status"] for r in ws.load_records("ep1")] == ["quarantined", "kept", "kept"]


def test_restore_all_and_missing_frames(make_project, client):
    ws, _ = make_project(frames=4)
    root = str(ws.root)
    for r in ws.load_records("ep1")[:3]:
        assert client.post("/api/pairs/ep1/quarantine", json={"output_dir": root, "filename": r["filename"], "quarantine": True}).json()["ok"]
    again = client.post("/api/pairs/ep1/quarantine", json={"output_dir": root, "filename": "ep1_00001.png", "quarantine": True})
    assert again.status_code == 404 and "isn't in the aligned folder" in again.json()["detail"]
    assert client.post("/api/pairs/ep1/restore-all", json={"path": root}).json() == {"restored": 3}
    assert len(ws.kept_records("ep1")) == 4


def test_a_frame_moves_completely_or_not_at_all(make_project, monkeypatch):
    ws, _ = make_project(frames=1)
    import framealigner.workspace as w
    real = w.replace_file

    def fail_second(src, dst):
        if "quarantine" in str(dst) and src.parent.name == "LR":
            raise PermissionError("in use")
        real(src, dst)
    monkeypatch.setattr(w, "replace_file", fail_second)
    with pytest.raises(OSError):
        ws.set_quarantined("ep1", ["ep1_00001.png"], True)
    assert len(ws.kept_records("ep1")) == 1


def test_damaged_records_are_rebuilt_from_the_images(make_project, client):
    ws, _ = make_project(frames=3)
    ws.set_quarantined("ep1", ["ep1_00002.png"], True)
    ws.records_file("ep1").write_text('[{"a":1}]x')
    assert [r["status"] for r in ws.load_records("ep1")] == ["kept", "quarantined", "kept"]
    listed = client.get("/api/projects").json()["projects"]
    assert [p["kept_count"] for p in listed] == [2]
    assert client.post("/api/project/load", json={"path": str(ws.root)}).status_code == 200


def test_damaged_project_file_uses_the_backup(make_project, client):
    ws, cfg = make_project(frames=0)
    cfg.project_name = "Renamed"
    ws.save_config(cfg)
    ws.config_path.write_text('{"project_name": "x", "pairs": [')
    data = client.post("/api/project/load", json={"path": str(ws.root)}).json()
    assert data["config"]["project_name"] == "Show" and "damaged" in data["notice"]
    # Saving from here must not replace the good backup with the damaged file
    ws.save_config(PipelineConfig.model_validate(data["config"]))
    assert json.loads(ws.backup_path.read_text())["project_name"] == "Show"


def test_unreadable_project_is_listed_with_the_reason(make_project, client):
    ws, _ = make_project(frames=0)
    ws.config_path.write_text("{")
    ws.backup_path.unlink(missing_ok=True)
    r = client.post("/api/project/load", json={"path": str(ws.root)})
    assert r.status_code == 422 and "damaged" in r.json()["detail"]
    assert "damaged" in client.get("/api/projects").json()["projects"][0]["error"]


def test_looking_creates_nothing(tmp_path, make_project, client):
    plain = tmp_path / "holiday photos"
    plain.mkdir()
    r = client.post("/api/project/load", json={"path": str(plain)})
    assert r.status_code == 404 and "isn't a FrameAligner project" in r.json()["detail"]
    assert names(plain) == []
    ws, _ = make_project(frames=0)
    before = sorted(ws.root.rglob("*"))
    assert client.get("/api/pairs/nope/records", params={"output_dir": str(ws.root)}).json()["records"] == []
    assert sorted(ws.root.rglob("*")) == before


def test_sync_is_dropped_when_cropping_or_resizing_changes(make_project, client):
    ws, cfg = make_project(frames=0)
    pair = cfg.pairs[0]
    lr, hr = (VideoInfo(p, 720, 540, 10, 25, 250, "h264", "yuv420p") for p in (pair.lr_path, pair.hr_path))
    ws.save_sync(pair, cfg, lr, hr, SyncSolution(ok=True))
    assert ws.load_sync(pair, cfg)

    changed = cfg.model_copy(deep=True)
    changed.preprocess.lr_resize_mode = "dimensions"
    assert ws.load_sync(pair, changed) is None
    assert client.post("/api/project/save", json=changed.model_dump()).json()["sync"] == {}
    changed.preprocess.lr_resize_mode = "none"  # changed back: the old sync fits again
    changed.align.scale = 4                     # and this one doesn't matter to a sync
    assert list(client.post("/api/project/save", json=changed.model_dump()).json()["sync"]) == [pair.id]

    # A sync from an older version has no note of its settings; it counts until they change
    data = json.loads(ws.sync_file(pair.id).read_text())
    del data["geometry"]
    ws.sync_file(pair.id).write_text(json.dumps(data))
    assert ws.load_sync(pair, changed)
    changed.preprocess.crop_black_borders = False
    ws.save_config(changed)
    assert ws.load_sync(pair, changed) is None


def test_old_projects_get_the_new_edit_threshold():
    old = PipelineConfig().model_dump()
    old.pop("settings_version")
    old["sync"]["bisect_jump_threshold_sec"] = 1.2
    assert PipelineConfig.model_validate(old).sync.bisect_jump_threshold_sec == 0.5
    old["sync"]["bisect_jump_threshold_sec"] = 2.0  # chosen by hand, so left alone
    assert PipelineConfig.model_validate(old).sync.bisect_jump_threshold_sec == 2.0
    assert PipelineConfig(sync=SyncConfig(bisect_jump_threshold_sec=1.2)).sync.bisect_jump_threshold_sec == 1.2


# ---------------------------------------------------------------- access

def test_other_websites_are_refused(make_project, client):
    ws, _ = make_project(frames=1)
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}, {"Host": "evil.example"}):
        r = client.get("/api/projects", headers=headers)
        assert r.status_code == 403 and "access-control-allow-origin" not in r.headers, headers
    for headers in ({}, {"Origin": "http://127.0.0.1:8765"}, {"Sec-Fetch-Site": "same-origin"}, {"Origin": "http://localhost:5173"}):
        assert client.get("/api/projects", headers=headers).status_code == 200, headers
    with pytest.raises(Exception):
        with client.websocket_connect("ws://127.0.0.1:8765/ws", headers={"Origin": "https://evil.example"}) as s:
            s.receive_json()
    with client.websocket_connect("ws://127.0.0.1:8765/ws", headers={"Origin": "http://127.0.0.1:8765"}) as s:
        assert s.receive_json()["type"] == "snapshot"


def test_opening_to_the_network_is_explicit(client, monkeypatch):
    lan = {"Host": "192.168.1.20:8765"}
    assert client.get("/api/presets", headers=lan).status_code == 403
    monkeypatch.setenv("FRAMEALIGNER_HOST", "0.0.0.0")
    assert client.get("/api/presets", headers=lan).status_code == 200
    assert client.get("/api/presets", headers={"Host": "evil.example"}).status_code == 403


def test_only_frames_of_the_project_can_be_read(make_project, client, tmp_path):
    ws, _ = make_project(frames=1)
    private = tmp_path / "private.png"
    imwrite_image(private, picture(64, 64))
    for name in (str(private), "../../../../../private.png", "..\\x.png", "C:x.png", ".."):
        q = {"output_dir": str(ws.root), "pair_name": "ep1", "filename": name}
        assert client.get("/api/preview/aligned", params=q).status_code == 400, name
        assert client.post("/api/pairs/ep1/quarantine", json={**q, "quarantine": True}).status_code == 400
    ok = {"output_dir": str(ws.root), "pair_name": "ep1", "filename": "ep1_00001.png"}
    assert client.get("/api/preview/aligned", params=ok).status_code == 200
    assert client.get("/api/preview/aligned", params={**ok, "view": "variant:../../x"}).status_code == 422
    assert client.get("/%2e%2e/%2e%2e/requirements.txt").text.startswith("<!") and private.exists()


def test_names():
    assert is_plain_name("ep 1 [BD] & more_00001.png")
    assert ProjectWorkspace("/p").pair_dir("..").name == "pair"
    assert ProjectWorkspace("/p").sync_file("../../x").parent.name == "_sync"


# ---------------------------------------------------------------- housekeeping

def test_every_setting_is_used():
    code = "\n".join(p.read_text(encoding="utf-8") for d in ("framealigner", "server") for p in (ROOT / d).glob("*.py") if p.name != "config.py")
    unused = [
        f"{section}.{name}" for section, field in PipelineConfig.model_fields.items() if hasattr(field.annotation, "model_fields")
        for name in field.annotation.model_fields if not re.search(rf"\b{name}\b", code)
    ]
    assert not unused, f"settings that do nothing: {unused}"
    assert all(PipelineConfig.model_validate(p["config"]).sync for p in get_presets().values())


def test_nothing_about_this_computer_is_shown_or_built_in(client):
    health = client.get("/api/health").json()
    assert "gpu" not in health and isinstance(health["cuda"], bool)
    files = [p for d in ("framealigner", "server", "tests", "web/src") for p in (ROOT / d).rglob("*") if p.suffix in (".py", ".js", ".jsx")]
    found = [p.name for p in files if re.search(r"\b[D-Z]:\\{1,2}\w", p.read_text(encoding="utf-8"))]
    assert not found, f"a fixed drive path in {found}"


def test_pair_names_stay_apart():
    a, b = (VideoPairSpec(id=i, name=i, lr_path="l", hr_path="h") for i in ("ep1", "ep2"))
    ws = ProjectWorkspace("/p")
    assert ws.aligned_dir(a.name) != ws.aligned_dir(b.name)


# ---------------------------------------------------------------- deleting a project

def listed(client):
    return [p["name"] for p in client.get("/api/projects").json()["projects"]]


def delete(client, ws, files=False):
    return client.post("/api/projects/delete", json={"path": str(ws.root), "delete_files": files})


def test_delete_only_takes_it_off_the_list(make_project, client):
    ws, _ = make_project(frames=2)
    assert listed(client) == ["Show"]  # found in the projects folder without ever being opened
    assert delete(client, ws).json() == {"ok": True, "folder_gone": False}
    assert listed(client) == [] and ws.exists() and len(ws.kept_records("ep1")) == 2
    client.post("/api/project/load", json={"path": str(ws.root)})
    assert listed(client) == ["Show"]


def test_delete_with_files_removes_only_what_the_app_made(make_project, client):
    ws, _ = make_project(frames=2)
    for d in ("_sync", "_cache", "EXPORT_DATASET/train", "EXPORT_DATASET_2", "EXPORT_DATASET mine", "LR"):
        (ws.root / d).mkdir(parents=True)
    (ws.root / "EXPORT_DATASET" / "train" / "a.png").write_bytes(b"1234")
    (ws.root / "LR" / "ep1.mkv").write_bytes(b"video")
    (ws.root / "notes.txt").write_text("mine")
    info = client.get("/api/projects/files", params={"path": str(ws.root)}).json()
    assert info["kinds"]["frames"]["files"] == 5 and info["kinds"]["dataset"] == {"files": 1, "bytes": 4}
    assert info["other"] == ["EXPORT_DATASET mine", "LR", "notes.txt"]
    assert delete(client, ws, files=True).json() == {"ok": True, "folder_gone": False}
    assert names(ws.root) == ["EXPORT_DATASET mine", "LR", "notes.txt"] and listed(client) == []


def test_delete_with_files_removes_an_empty_folder(make_project, client):
    ws, _ = make_project(frames=1)
    assert delete(client, ws, files=True).json()["folder_gone"] and not ws.root.exists()


def test_delete_refuses_what_it_should(make_project, client, tmp_path, monkeypatch):
    other = tmp_path / "Holiday"
    (other / "pairs").mkdir(parents=True)
    r = client.post("/api/projects/delete", json={"path": str(other), "delete_files": True})
    assert r.status_code == 400 and (other / "pairs").is_dir()
    assert client.post("/api/projects/delete", json={"path": " ", "delete_files": True}).status_code == 400

    ws, cfg = make_project(frames=1)
    monkeypatch.setitem(runner.state, "running", True)
    monkeypatch.setitem(runner.state, "output_dir", str(ws.root))
    assert delete(client, ws, files=True).status_code == 409 and ws.exists()
    monkeypatch.setitem(runner.state, "running", False)

    cfg.pairs[0].lr_path = str(ws.root / "pairs" / "ep1" / "source.mkv")
    ws.save_config(cfg)
    r = delete(client, ws, files=True)
    assert r.status_code == 400 and "Move it out first" in r.json()["detail"] and len(ws.kept_records("ep1")) == 1


def test_a_failed_delete_can_be_repeated(make_project, client, monkeypatch):
    ws, _ = make_project(frames=1)
    real = workspace.shutil.rmtree

    def busy(path, *a, **k):
        raise PermissionError(13, "in use", str(path))
    monkeypatch.setattr(workspace.shutil, "rmtree", busy)
    r = delete(client, ws, files=True)
    assert r.status_code == 409 and "Close any program" in r.json()["detail"]
    assert listed(client) == ["Show"]
    monkeypatch.setattr(workspace.shutil, "rmtree", real)
    assert delete(client, ws, files=True).json()["folder_gone"]


def test_scripts_are_served_as_scripts_whatever_windows_says(client):
    """Another program can register .js as plain text in Windows, and then the page stays blank."""
    page = client.get("/").text
    for ref, kind in ((re.search(r'src="(/assets/[^"]+\.js)"', page), "javascript"), (re.search(r'href="(/assets/[^"]+\.css)"', page), "text/css")):
        assert kind in client.get(ref.group(1)).headers["content-type"]
    import subprocess
    import sys
    code = (
        "import mimetypes; mimetypes.init(); mimetypes.add_type('text/plain', '.js'); mimetypes.add_type('text/plain', '.css')\n"
        "import server.api; print(mimetypes.guess_type('a.js')[0], mimetypes.guess_type('a.css')[0], mimetypes.guess_type('a.svg')[0])"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert out.stdout.split() == ["application/javascript", "text/css", "image/svg+xml"], out.stderr


def test_every_theme_has_every_colour():
    src = ROOT / "web" / "src"
    themes = (src / "themes.css").read_text(encoding="utf-8")
    blocks = dict(re.findall(r'(:root|\[data-theme="\w+"\]) \{(.*?)\n\}', themes, re.S))
    assert len(blocks) == 4
    base = set(re.findall(r"(--[\w-]+):", blocks[":root"])) | {"--r-lg", "--r-md", "--r-sm", "--font"}
    for body in blocks.values():
        assert set(re.findall(r"(--[\w-]+):", body)) <= base
    for f in (*src.rglob("*.jsx"), *src.rglob("*.css")):
        assert set(re.findall(r"var\((--[\w-]+)", f.read_text(encoding="utf-8"))) <= base, f
    ids = re.findall(r'id: "(\w+)"', (src / "themes.js").read_text(encoding="utf-8"))
    assert ids == ["rose", *re.findall(r'data-theme="(\w+)"', themes)]
