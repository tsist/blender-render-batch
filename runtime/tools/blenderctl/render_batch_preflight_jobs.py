"""Controllable *input preflight* for trusted projects on a local Linux filesystem.

There is no rendering/encoding here. A resume rechecks all inputs in a fresh
attempt. The single published receipt, not intermediate work, means success.
"""
import contextlib
import ctypes
import errno
import fcntl
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

from protocol import Failure, atomic_json, envelope, read_json


@contextlib.contextmanager
def lock(path, nonblock=False):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblock else 0))
        except BlockingIOError as exc:
            raise Failure("CONFLICT", "A preflight writer is running") from exc
        yield
    finally:
        os.close(fd)


def register_directory(staged, batch):
    """Publish a complete job directory without replacing even an empty job."""
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, "renameat2", None)
    if rename is None:
        raise Failure("UNSUPPORTED", "Linux preflight needs libc renameat2")
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(staged), -100, os.fsencode(batch), 1) != 0:  # AT_FDCWD, RENAME_NOREPLACE
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            raise Failure("CONFLICT", "Preflight name already reserved")
        if code in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
            raise Failure("UNSUPPORTED", "Linux preflight needs atomic no-replace directory rename")
        raise OSError(code, os.strerror(code), batch)


@contextlib.contextmanager
def initialize_job(batch, spec):
    staged = Path(tempfile.mkdtemp(prefix=".preflight-init-", dir=batch.parent))
    registered = False
    try:
        atomic_json(staged / "request.json", spec)
        with lock(staged / ".writer", True):
            # Keep this descriptor locked across the directory rename. A resume
            # cannot reach the name before the specification is complete or take
            # the writer slot while the original invocation remains alive.
            register_directory(staged, batch)
            registered = True
            yield
    finally:
        if not registered:
            shutil.rmtree(staged, ignore_errors=True)


def writer_present(path):
    try:
        with lock(path, True):
            return False
    except Failure as exc:
        if exc.code == "CONFLICT":
            return True
        raise


def run_owned_probe(argv, checkpoint, **kwargs):
    timeout = kwargs.pop("timeout")
    launcher = Path(__file__).with_name("render_batch_probe_exec.py")
    # The child arms its parent-death signal *before* running the probe binary.
    proc = subprocess.Popen([sys.executable, "-I", str(launcher), str(os.getpid()), *argv],
                            start_new_session=True, **kwargs)
    try:
        end = time.monotonic() + timeout
        while proc.poll() is None:
            checkpoint()
            if time.monotonic() >= end:
                raise Failure("TIMEOUT", "Input probe exceeded its time limit")
            time.sleep(0.05)
        return subprocess.CompletedProcess(argv, proc.returncode)
    finally:
        # This supervisor alone reaps its child. Only signal its new group
        # while the leader is our unreaped child; never signal a stored pid.
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()


def publish(batch, result):
    # No overwrite even if an intervening receipt exists. Crash before link:
    # no success. Crash after link: the same fully written receipt is visible.
    receipt = batch / "preflight.json"
    candidate = batch / (".receipt-" + uuid.uuid4().hex + ".json")
    try:
        atomic_json(candidate, result)
        os.link(candidate, receipt)
        fd = os.open(batch, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        candidate.unlink(missing_ok=True)


def dispatch_preflight(args, directory, attempt_fn, normalize, executable):
    op = args.batch_action
    name = args.job_id or ("preflight-" + uuid.uuid4().hex)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name):
        raise Failure("INVALID_REQUEST", "Invalid preflight job name")
    batch = directory / name
    receipt, state, config = (batch / p for p in ("preflight.json", "state.json", "request.json"))
    writer, control, cancel = (batch / p for p in (".writer", ".control", "cancel.request"))
    if op == "preflight":
        manifest = normalize(read_json(args.manifest))
        if any("cache_manifest" in shot for shot in manifest["shots"]):
            raise Failure("INVALID_REQUEST", "Linux preflight does not qualify simulation-cache receipts")
        blender = str(executable(args.blender.resolve()))
        directory.mkdir(parents=True, exist_ok=True)
        ownership = initialize_job(batch, {"manifest": manifest, "blender": blender})
    elif not batch.is_dir() or batch.is_symlink():
        raise Failure("NOT_FOUND", "Unknown preflight job")
    else:
        ownership = lock(writer, True)

    def respond(data):
        return envelope("render.batch." + op, name, data,
                        artifacts={"preflight": str(receipt)} if receipt.is_file() else {})

    if op in {"preflight-status", "preflight-cancel"}:
        with lock(control):
            if receipt.is_file():
                if op == "preflight-cancel":
                    raise Failure("CONFLICT", "Preflight has already finished")
                return respond(read_json(receipt))
            data = read_json(state) if state.is_file() else {"state": "initializing", "render_started": False}
            live = writer_present(writer)
            if op == "preflight-cancel":
                if not live or data["state"] != "checking":
                    raise Failure("CONFLICT", "No active input check")
                atomic_json(cancel, {"requested": True})
            if not live and data["state"] in {"checking", "initializing"}:
                data["state"] = "interrupted"
            data["cancellation_requested"] = cancel.exists()
            return respond(data)

    with ownership:
        with lock(control):
            if op == "preflight-resume":
                if receipt.is_file():
                    raise Failure("CONFLICT", "Completed input check is immutable")
                if not config.is_file():
                    raise Failure("CONFLICT", "No saved input request exists; start a new preflight")
                saved = read_json(config)
                manifest, blender = saved["manifest"], saved["blender"]
            cancel.unlink(missing_ok=True)
            attempt = Path(tempfile.mkdtemp(prefix="attempt-", dir=batch))
            running = {"state": "checking", "attempt": attempt.name, "render_started": False}
            atomic_json(state, running)

        def checkpoint():
            if cancel.exists():
                raise Failure("CANCELLED", "Input check cancelled; no render started")

        try:
            result = attempt_fn(manifest, blender, attempt, checkpoint,
                                lambda argv, **kwargs: run_owned_probe(argv, checkpoint, **kwargs))
            with lock(control):
                checkpoint()
                publish(batch, {**result, "attempt": attempt.name})
        except (Failure, OSError, ValueError) as exc:
            with lock(control):
                atomic_json(state, {**running, "state": "cancelled" if
                                    isinstance(exc, Failure) and exc.code == "CANCELLED" else "failed"})
            raise
        return respond(read_json(receipt))
