# 08 A package for other PCs

20 December 2026
**Owner:** Claude (with Vaibhav Bhat)

`packages/FrameAligner-1.0.0-windows.zip` lets someone try FrameAligner on 64-bit Windows 10 or 11 without installing anything first.

## What the other person does

Extract the zip, double-click **Start FrameAligner**, and wait once while it downloads its parts. Everything lands inside that folder,
so deleting the folder removes it, and any Python they already have is left alone.

If the PC has an NVIDIA card, the first start asks:

| Choice | Download | Gives |
|---|---|---|
| 1 Standard | about 150 MB | Everything, with the standard fine warp |
| 2 With GPU alignment | about 3 GB | PyTorch and the RAFT model as well |

**Add GPU alignment** adds the second choice later. If that part fails, the app still works without it.

## Making it again

    python tools/make_package.py

It uses only files committed to git, and leaves out tests, notes and backups. Raise `__version__` in `framealigner/__init__.py` for a new
release. Someone who has an older one can copy the new files over it, and it updates its parts if needed.

## Also changed in the app

- It opens the browser when it's ready instead of after a fixed moment.
- Starting it twice opens the page of the one already running. If another program uses its port, it takes the next free one.
- Settings says when GPU RAFT isn't installed. The app then uses the standard fine warp, as before.

## How it was checked

The starter was run in Wine, a Windows stand-in, with a stand-in for the downloads: first start, second start, both choices, adding the GPU part later,
failed downloads, an update, starting from inside the zip, and a folder name with spaces, brackets and `&`. The packaged app was
run on Linux with the exact library versions it installs, through to a finished dataset.

**Not checked yet:** the real downloads on a real Windows PC, and RAFT itself.

**Main files:** `tools/make_package.py`, `tools/package/`, `app.py`
