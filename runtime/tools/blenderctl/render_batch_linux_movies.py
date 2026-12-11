"""Bounded short-film review in the same private PID/mount worker contract."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from protocol import Failure, atomic_json, digest, read_json
from render_batch import copy_verified
from render_batch_linux import guarded_snapshot
from render_batch_linux_isolation import HERE, namespace, reserve_disk, sealed, supervise
from render_batch_preflight_jobs import lock, register_directory

MEDIA = HERE.parent / "render_batch_media" / "__init__.py"
MAX_FRAMES = 128
MAX_BYTES = 256 * 2**20


def media_task(cfg, frames, size, work, checkpoint):
    cmd = namespace(work)
    cmd += ["--ro-bind", str(MEDIA), "/runtime/tools/render_batch_media/__init__.py",
            "--ro-bind", str(HERE / "render_batch_linux_movie_worker.py"), "/app/media.py"]
    for name, rec in cfg["encoders"].items():
        if digest(Path(rec["file"])) != rec["sha256"]:
            raise Failure("CONFLICT", f"Verified {name} executable changed")
        cmd += ["--ro-bind", rec["file"], "/app/" + name]
    if len(frames) > MAX_FRAMES or sum(p.stat().st_size for p,_ in frames) > MAX_BYTES:
        raise Failure("RESOURCE_LIMIT", "Isolated local review limit is 128 frames / 256 MiB per encode")
    with contextlib.ExitStack() as opened:
        handles = []
        for index, (path, sha) in enumerate(frames):
            checkpoint()
            fd = opened.enter_context(sealed(path, sha))
            handles.append(fd)
            cmd += ["--ro-bind-data", str(fd), f"/input/{index:06d}.png"]
        cmd += ["--", "/usr/bin/python3", "-I", "/app/media.py", json.dumps({
                "mode": "encode" if frames else "probe", "count": len(frames), "size": size, "threads": cfg["manifest"]["cpu_threads"]})]
        supervise(cmd, handles, work, checkpoint, cfg["timeout"])
    return read_json(work / "media.json")


def publish_movie(batch, attempt, parent, label, entries, size, cfg, checkpoint):
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / label
    # The entire ordered frame list is part of the output identity.
    frame_ids = [rec["binding"] for _,rec in entries]
    hashes = [rec["sha256"] for _,rec in entries]
    sig = hashlib.sha256(json.dumps([frame_ids, hashes, size, cfg["encoders"]],
                                    sort_keys=True).encode()).hexdigest()
    delivery = {"path": "review.mp4", "binding": sig, "frame_hashes": hashes, "width": size[0],
                "height": size[1], "frames": len(entries), "fps": 24, "codec": "h264",
                "color": {"primaries": "bt709", "transfer": "bt709", "matrix": "bt709", "range": "tv",
                          "conversion": "full sRGB to limited BT.709 using zscale"}}
    if os.path.lexists(target):
        if target.is_symlink() or not target.is_dir() or (target / "receipt.json").is_symlink():
            raise Failure("CONFLICT", "Foreign review destination")
        rec = read_json(target / "receipt.json")
        path = target / "review.mp4"
        if (not isinstance(rec,dict) or set(rec) != set(delivery) | {"sha256"}
                or any(type(rec[k]) is not type(v) or rec[k] != v for k,v in delivery.items())
                or path.is_symlink() or not path.is_file()
                or digest(path) != rec.get("sha256")):
            raise Failure("CONFLICT", "Stored review does not match this frozen ordered frame list")
        return path
    reserve_disk(batch, cfg["manifest"]["min_free_mb"], 3 * sum(p.stat().st_size for p,_ in entries))
    work = Path(tempfile.mkdtemp(prefix="encode-", dir=attempt))
    rec = media_task(cfg, [(p, r["sha256"]) for p,r in entries], size, work, checkpoint)
    output = work / "review.mp4"
    if (rec.get("codec") != "h264" or rec.get("width") != size[0] or rec.get("height") != size[1]
            or rec.get("frames") != len(entries) or rec.get("fps") != 24
            or rec.get("sha256") != digest(output)):
        raise Failure("VALIDATION_FAILED", "Verified media publication receipt differs from worker output")
    dest = Path(tempfile.mkdtemp(prefix=".movie-", dir=parent))
    try:
        copy_verified(output, dest / "review.mp4", rec["sha256"], reader=guarded_snapshot)
        atomic_json(dest / "receipt.json", {**rec,"path":"review.mp4","binding":sig,"frame_hashes":hashes})
        with lock(batch / ".control"):
            checkpoint()
            register_directory(dest, target)
    finally:
        if dest.exists():
            shutil.rmtree(dest)
    return target / "review.mp4"
