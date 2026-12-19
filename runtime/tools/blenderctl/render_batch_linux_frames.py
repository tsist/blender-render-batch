"""Foreground, frame-only Linux batch transaction. Windows movie jobs stay separate."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import uuid

from protocol import Failure, atomic_json, digest, envelope, read_json
from render_batch import BATCH_ID, absolute_file, copy_verified, normalize_batch, relative_name
from render_batch_linux import guarded_snapshot
from render_batch_linux_isolation import HERE, reserve_disk, run
from render_batch_linux_movies import MAX_FRAMES, MEDIA, media_task, publish_movie
from render_batch_preflight_jobs import lock, register_directory, writer_present

STAGES = (("preview", (480, 270)), ("final", (1920, 1080)))
FORMAT = "linux-cpu-frames/1"


def fail(condition, message, code="CONFLICT"):
    if not condition:
        raise Failure(code, message)


def identity(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def implementation():
    return {"media": digest(MEDIA), **{name: digest(HERE / name) for name in
            ("render_batch_linux_worker.py", "source_render_settings.py", "render_batch_linux_isolation.py",
             "render_batch_linux_frames.py", "render_batch_linux_movies.py", "render_batch_linux_movie_worker.py")}}


def verify_png(file, size):
    from PIL import Image
    fail(file.is_file() and not file.is_symlink() and file.stat().st_size <= 20 * 1024 * 1024,
         "Missing or oversized frame", "VALIDATION_FAILED")
    try:
        with file.open("rb") as stream:
            header = stream.read(33)
        fail(len(header) == 33 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[24] == 8
             and header[25] in (2, 6), "Expected an 8-bit RGB/RGBA PNG", "VALIDATION_FAILED")
        with Image.open(file) as im:
            fail(im.format == "PNG" and im.size == size and not im.is_animated,
                 "Frame dimensions/format mismatch", "VALIDATION_FAILED")
            im.verify()
        with Image.open(file) as im:
            im.load()  # CRC structure alone does not verify that the pixel stream decodes.
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise Failure("VALIDATION_FAILED", "Frame failed PNG verification: " + str(exc)) from exc


def bindings(shot):
    project = Path(shot["project"])
    names = [(project.name, shot["expected_sha256"])]
    for member in shot["resources"]:
        name = relative_name(member["path"]).as_posix()
        names.append((name, member["expected_sha256"]))
    fail(len(names) <= 257 and len({key for key, _ in names}) == len(names),
         "Duplicate or excessive frozen input members", "INVALID_REQUEST")
    return names


def initial(args, root):
    # Check optional dependencies before registering or starting any child.
    try:
        import PIL.Image
    except ImportError as exc:
        raise Failure("UNSUPPORTED", "Linux verified frame publication needs Pillow") from exc
    fail(shutil.which("bwrap"), "Linux frame batches require bubblewrap", "UNSUPPORTED")
    still = getattr(args, "linux_cpu_still", False)
    manifest = normalize_batch(read_json(args.manifest), cpu_still=still)
    fail(all(s["device"] == {"backend": "CPU"} and "cache_manifest" not in s for s in manifest["shots"]),
         "This backend only accepts local CPU shots without simulation-cache manifests", "UNSUPPORTED")
    fail(30 <= args.timeout <= 86400, "Use a 30–86400 second timeout", "INVALID_REQUEST")
    blender = absolute_file(args.blender.resolve())
    job_id = args.linux_job_id or uuid.uuid4().hex[:16]
    fail(BATCH_ID.fullmatch(job_id), "Invalid batch id", "INVALID_REQUEST")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    batch = root / job_id
    staged = Path(tempfile.mkdtemp(prefix=".linux-frame-init-", dir=root))
    try:
        for s in manifest["shots"]:
            src = Path(s["project"]).parent
            for name, sha in bindings(s):
                inp = absolute_file(src / name)
                reserve_disk(staged, manifest["min_free_mb"], inp.stat().st_size)
                copy_verified(inp, staged / "inputs" / s["id"] / name, sha, reader=guarded_snapshot)
        cfg = {"format": FORMAT, "manifest": manifest, "blender": str(blender), "binary_sha256": digest(blender),
               "implementation": implementation(), "timeout": args.timeout}
        if still:
            cfg["cpu_still"] = True
        if args.linux_cpu_review:
            fail(args.ffmpeg and args.ffprobe, "Review needs absolute --ffmpeg and --ffprobe paths", "INVALID_REQUEST")
            fail(sum(s["frame_end"] - s["frame_start"] + 1 for s in manifest["shots"]) <= MAX_FRAMES,
                 "This bounded local CPU review supports at most 128 ordered frames", "RESOURCE_LIMIT")
            cfg["encoders"] = {k: {"file": str(absolute_file(getattr(args, k))),
                                   "sha256": digest(absolute_file(getattr(args, k)))} for k in ("ffmpeg", "ffprobe")}
            checkdir = staged / "media-preflight"
            checkdir.mkdir()
            media_task(cfg, [], (0, 0), checkdir, lambda: None)
        atomic_json(staged / "request.json", cfg)
        atomic_json(staged / "status.json", {"batch_id": job_id, "backend": FORMAT, "state": "queued",
                    "verified_frames": 0, "review": None, "outputs": ("one CPU Cycles still" if still else "frames and H.264" if cfg.get("encoders") else "frame sequences only")})
        owner = lock(staged / ".writer", True)
        owner.__enter__()
        try:
            register_directory(staged, batch)
            return batch, owner
        except BaseException:
            owner.__exit__(None, None, None)
            raise
    finally:
        if staged.exists():
            shutil.rmtree(staged)


def check_record(target, binding, size, shot, stage, frame):
    fail(target.is_dir() and not target.is_symlink(), "Frame target exists without a valid committed directory")
    fail(not (target / "receipt.json").is_symlink(), "Symbolic frame receipt")
    rec = read_json(target / "receipt.json")
    canonical = {"binding": binding, "width": size[0], "height": size[1], "shot": shot,
                 "stage": stage, "frame": frame}
    fail(isinstance(rec, dict) and set(rec) == set(canonical) | {"sha256"} and
         all(type(rec[k]) is type(v) and rec[k] == v for k,v in canonical.items()),
         "Committed frame receipt declares a different shot, stage, frame, size or binding")
    file = target / "frame.png"
    fail(rec.get("binding") == binding and file.is_file() and not file.is_symlink()
         and digest(file) == rec.get("sha256"), "Frame/configuration differs from its committed receipt")
    verify_png(file, size)
    return rec


@contextlib.contextmanager
def cpu_slot(root):
    guard = lock(root / ".linux-cpu-slot", True)
    try:
        guard.__enter__()
    except Failure as exc:
        if exc.code == "CONFLICT":
            raise Failure("CONFLICT", "Another CPU batch owns this job root; resume after it exits") from exc
        raise
    try:
        yield
    finally:
        guard.__exit__(None, None, None)


def execute(batch):
    statusfile, cancel = batch / "status.json", batch / "cancel.request"
    cfg = read_json(batch / "request.json")
    fail(cfg["format"] == FORMAT and implementation() == cfg["implementation"], "Worker implementation changed")
    blender = Path(cfg["blender"])
    fail(digest(blender) == cfg["binary_sha256"], "Blender executable changed")
    status = read_json(statusfile)
    attempt = Path(tempfile.mkdtemp(prefix="attempt-", dir=batch))
    committed = 0

    def checkpoint():
        if cancel.exists():
            raise Failure("CANCELLED", "Batch paused; previously committed frames retained")

    def update(**values):
        status.update(values, verified_frames=committed)
        atomic_json(statusfile, status)

    with lock(batch / ".control"):
        cancel.unlink(missing_ok=True)
        update(state="running", attempt=attempt.name, message="")
    try:
        with cpu_slot(batch.parent):
            final_list = []
            for shot in cfg["manifest"]["shots"]:
                project = Path(shot["project"]).name
                frozen = [(k, batch / "inputs" / shot["id"] / k, h) for k, h in bindings(shot)]
                base = {"threads": cfg["manifest"]["cpu_threads"], "project": project,
                        "members": [name for name, _, _ in frozen], "shot": shot}
                stages = STAGES
                if cfg.get("cpu_still"):
                    d = cfg["manifest"]["delivery"]
                    base["cpu_still_samples"] = d["samples"]
                    stages = (("still", (d["width"], d["height"])),)
                checkpoint()
                probe = Path(tempfile.mkdtemp(prefix="probe-", dir=attempt))
                run(blender, frozen, {**base, "operation": "probe"}, probe, checkpoint, cfg["timeout"])
                capture = read_json(probe / "identity.json")
                fail(isinstance(capture.get("build"), str) and isinstance(capture.get("source_settings"), dict),
                     "Missing frozen probe identity")
                for stage, size in stages:
                    phase_list = []
                    for frame in range(shot["frame_start"], shot["frame_end"] + 1):
                        checkpoint()
                        parent = batch / "frames" / shot["id"] / stage
                        parent.mkdir(parents=True, exist_ok=True)
                        target = parent / f"{frame:06d}"
                        key = identity({"config": cfg, "capture": capture, "shot": shot["id"], "stage": stage,
                                        "size": size, "frame": frame})
                        if os.path.lexists(target):
                            rec = check_record(target, key, size, shot["id"], stage, frame)
                        else:
                            reserve_disk(attempt, cfg["manifest"]["min_free_mb"], 12 * size[0] * size[1])
                            work = Path(tempfile.mkdtemp(prefix="frame-", dir=attempt))
                            run(blender, frozen, {**base, "operation": "frame", "frame": frame, "size": size,
                                "identity": capture}, work, checkpoint, cfg["timeout"])
                            fail(capture == read_json(work / "identity.json"), "Frame source differs from probe")
                            png = work / "frame.png"
                            verify_png(png, size)
                            dest = Path(tempfile.mkdtemp(prefix=".incoming-", dir=parent))
                            try:
                                sha = digest(png)
                                copy_verified(png, dest / "frame.png", sha, reader=guarded_snapshot)
                                rec = {"binding": key, "sha256": sha, "width": size[0],
                                       "height": size[1], "shot": shot["id"], "stage": stage, "frame": frame}
                                atomic_json(dest / "receipt.json", rec)
                                # Serialize cancellation against commit. PNG + receipt appear together.
                                with lock(batch / ".control"):
                                    checkpoint()
                                    register_directory(dest, target)
                            finally:
                                if dest.exists():
                                    shutil.rmtree(dest)
                        phase_list.append((target / "frame.png", rec))
                        committed += 1
                        update(shot=shot["id"], stage=stage, frame=frame)
                    if cfg.get("encoders"):
                        update(phase="encoding", shot=shot["id"], stage=stage)
                        publish_movie(batch, attempt, batch / "movies" / "shots" / shot["id"], stage,
                                      phase_list, size, cfg, checkpoint)
                        if stage == "final":
                            final_list.extend(phase_list)
            review = None
            if cfg.get("encoders"):
                update(phase="encoding_ordered_review")
                review = str(publish_movie(batch, attempt, batch / "movies", "ordered", final_list,
                                           (1920,1080), cfg, checkpoint).relative_to(batch))
            with lock(batch / ".control"):
                checkpoint()
                update(state="completed", review=review, phase="completed")
    except Exception as exc:
        update(state="paused" if isinstance(exc, Failure) and exc.code == "CANCELLED" else "failed",
               message=str(exc)[:1600])
        raise
    return status


def dispatch_frames(args, root):
    op = args.batch_action
    fail(not args.background, "Run Linux frame batches in the foreground or a managed shell", "UNSUPPORTED")
    if op == "submit":
        batch, owner = initial(args, root)
    else:
        fail(BATCH_ID.fullmatch(args.batch_id), "Invalid batch id", "INVALID_REQUEST")
        batch = root / args.batch_id
        fail(batch.is_dir() and not batch.is_symlink() and (batch / "request.json").is_file()
             and read_json(batch / "request.json").get("format") == FORMAT,
             "No Linux frame batch; Linux cannot control Windows jobs", "UNSUPPORTED")
        if op == "resume":
            owner = lock(batch / ".writer", True)
            owner.__enter__()
    if op in {"submit", "resume"}:
        try:
            if op == "resume":
                fail(read_json(batch / "status.json")["state"] != "completed", "Completed batch is immutable")
            status = execute(batch)
        finally:
            owner.__exit__(None, None, None)
    else:
        seconds = getattr(args, "wait_seconds", 0)
        fail(0 <= seconds <= 55, "Batch wait must be 0–55 seconds", "INVALID_REQUEST")
        end = time.monotonic() + seconds
        while True:
            with lock(batch / ".control"):
                status = read_json(batch / "status.json")
                live = writer_present(batch / ".writer")
                if not live and status["state"] in ("running", "queued"):
                    status["state"] = "interrupted"
                if op == "cancel":
                    fail(live and status["state"] == "running", "No running Linux batch")
                    atomic_json(batch / "cancel.request", {"requested": True})
                    status["cancellation_requested"] = True
            if not live or op != "wait" or time.monotonic() >= end or status["state"] in {"failed","paused","completed"}:
                break
            time.sleep(.1)
    return envelope("render.batch." + op, batch.name, status, artifacts={"batch_directory": str(batch),
                    "status": str(batch / "status.json"), "frames": str(batch / "frames")})
