#!/usr/bin/env python3
"""
Make a zip that runs FrameAligner on someone else's Windows PC.

    python tools/make_package.py            ->  packages/FrameAligner-<version>-windows.zip

It holds the app, a starter, and uv.exe, which fetches a private Python and the exact
library versions listed in tools/package/requirements.lock on the first start. It also
offers PyTorch and RAFT there, if the PC has an NVIDIA card. Only files committed to git go in, so
nothing of yours slips along.

To move to newer library versions, refresh the lock first:

    uv pip compile requirements.txt --python-version 3.13 --python-platform windows \
        --generate-hashes --no-annotate --no-header -o tools/package/requirements.lock
"""

import io
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "tools" / "package"
PYTHON = "3.13.18"
UV = "0.14.0"
# What the app needs to run. Tests, page sources, notes and backups stay out.
PARTS = ("app.py", "framealigner/", "server/", "web/dist/")


def version() -> str:
    return re.search(r'__version__ = "(.+?)"', (ROOT / "framealigner" / "__init__.py").read_text(encoding="utf-8")).group(1)


def app_files() -> dict:
    """Path to content, as committed."""
    changed = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    if changed.strip():
        sys.exit("Commit your changes first, so the package holds exactly what git has:\n" + changed)
    raw = subprocess.run(["git", "archive", "--format=zip", "HEAD"], cwd=ROOT, capture_output=True, check=True).stdout
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files = {n: z.read(n) for n in z.namelist() if n.startswith(PARTS) and not n.endswith("/")}
        fonts = {n: z.read(n) for n in z.namelist() if n.startswith("web/src/fonts/") and n.endswith("LICENSE.txt")}
    return {"app/" + n: d for n, d in files.items()} | {"licenses/" + Path(n).name: d for n, d in fonts.items()}


def uv_files() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, "-m", "pip", "download", f"uv=={UV}", "--no-deps", "--only-binary=:all:",
                        "--platform", "win_amd64", "-d", tmp, "-q"], check=True)
        with zipfile.ZipFile(next(Path(tmp).glob("uv-*.whl"))) as z:
            out = {}
            for n in z.namelist():
                name = n.rsplit("/", 1)[-1]
                if name == "uv.exe":
                    out["tools/uv.exe"] = z.read(n)
                elif name.startswith("LICENSE"):
                    out[f"licenses/uv-{name}.txt"] = z.read(n)
            return out


def build(out_dir: Path = ROOT / "packages") -> Path:
    files = app_files() | uv_files()
    files["app/requirements.lock"] = (HERE / "requirements.lock").read_bytes()
    for name in ("Start FrameAligner.bat", "Add GPU alignment.bat", "READ ME FIRST.txt"):
        text = (HERE / name).read_text(encoding="utf-8").replace("@PYTHON@", PYTHON)
        files[name] = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii")  # cmd needs CRLF

    out_dir.mkdir(exist_ok=True)
    target = out_dir / f"FrameAligner-{version()}-windows.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in sorted(files):
            z.writestr(f"FrameAligner/{name}", files[name])
    return target


if __name__ == "__main__":
    path = build()
    print(f"{path}  ({path.stat().st_size / 1e6:.1f} MB)")
