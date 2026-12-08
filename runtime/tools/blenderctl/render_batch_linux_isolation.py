"""Isolated Linux CPU workers for trusted local projects. No host HOME or source mounts."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from protocol import Failure
from render_batch import check_disk, DiskPaused
from render_batch_linux import guarded_snapshot

HERE = Path(__file__).resolve().parent


def reserve_disk(directory, reserve, additional):
    try:
        check_disk(directory, reserve, additional)
    except DiskPaused as exc:
        raise Failure("RESOURCE_LIMIT", str(exc)) from exc


@contextlib.contextmanager
def sealed(path, expected):
    """Hand the child the bytes we hashed, not a pathname it can reopen later."""
    fd = os.memfd_create("batch-input", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        checksum = hashlib.sha256()
        with os.fdopen(os.dup(fd), "wb") as dest, guarded_snapshot(path) as guard:
            for block in guard.chunks():
                dest.write(block)
                checksum.update(block)
        if checksum.hexdigest() != expected:
            raise Failure("CONFLICT", f"Frozen bytes changed: {path.name}")
        # UAPI linux/fcntl.h; some portable Python builds omit the named constants.
        fcntl.fcntl(fd, getattr(fcntl, "F_ADD_SEALS", 1033), 0x0f)
        os.lseek(fd, 0, os.SEEK_SET)
        yield fd
    finally:
        os.close(fd)


def namespace(work):
    bw = shutil.which("bwrap")
    if not bw:
        raise Failure("UNSUPPORTED", "Linux frame batches require bubblewrap with user/PID namespaces")
    cmd = [bw, "--unshare-user", "--unshare-pid", "--unshare-ipc", "--die-with-parent",
           "--new-session", "--clearenv", "--setenv", "HOME", "/tmp", "--setenv", "PATH", "/usr/bin",
           "--setenv", "LANG", "C.UTF-8", "--setenv", "OPENBLAS_NUM_THREADS", "1",
           "--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
           "--dir", "/input", "--dir", "/app", "--dir", "/runtime/tools/blenderctl", "--bind", str(work), "/work",
           "--chdir", "/work"]
    for dirname in ("lib", "lib64", "bin", "sbin"):
        source = Path("/") / dirname
        if source.is_dir():
            cmd += (["--symlink", os.readlink(source), str(source)] if source.is_symlink()
                    else ["--ro-bind", str(source), str(source)])
    for system_item in ("/etc/ld.so.cache", "/etc/alternatives"):
        if Path(system_item).exists():
            cmd += ["--ro-bind", system_item, system_item]
    return cmd


def supervise(cmd, handles, work, checkpoint, timeout):
    # Arm death protection before bubblewrap starts; bubblewrap also protects its namespace init.
    wrapper = HERE / "render_batch_probe_exec.py"
    with (work / "worker.log").open("xb") as out:
        proc = subprocess.Popen([sys.executable, "-I", str(wrapper), str(os.getpid()), *cmd],
                                pass_fds=handles, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
        try:
            until = time.monotonic() + timeout
            while proc.poll() is None:
                checkpoint()
                if time.monotonic() >= until:
                    raise Failure("TIMEOUT", "Isolated batch worker exceeded its deadline")
                time.sleep(.05)
        finally:
            if proc.returncode is None:
                proc.kill()
                proc.wait()
        if proc.returncode:
            with (work / "worker.log").open("rb") as log:
                log.seek(max(0, os.fstat(log.fileno()).st_size - 1750))
                tail = log.read().decode("utf-8", "replace")
            raise Failure("WORKER_FAILED", f"Isolated batch worker exited {proc.returncode}: {tail}")


def run(blender, frozen, request, work, checkpoint, timeout):
    """Private mount and PID namespaces. The worker sees no host job/control directory."""
    cmd = namespace(work)
    # Mount the official portable runtime, not the arbitrary enclosing directory.
    cmd += ["--ro-bind", str(blender), "/app/blender"]
    for member in sorted(blender.parent.iterdir()):
        if member.is_dir() and not member.is_symlink() and (member.name == "lib" or re.fullmatch(r"\d+\.\d+", member.name)):
            cmd += ["--ro-bind", str(member), "/app/" + member.name]
    for name in ("render_batch_linux_worker.py", "source_render_settings.py", "protocol.py"):
        cmd += ["--ro-bind", str(HERE / name), "/runtime/tools/blenderctl/" + name]
    with contextlib.ExitStack() as opened:
        handles = []
        for name, path, sha in frozen:
            fd = opened.enter_context(sealed(path, sha))
            handles.append(fd)
            cmd += ["--ro-bind-data", str(fd), "/input/" + name]
        cmd += ["--", "/app/blender", "--background", "--factory-startup", "--disable-autoexec",
                "--offline-mode", "--threads", str(request["threads"]), "/input/" + request["project"],
                "--python-exit-code", "49", "--python", "/runtime/tools/blenderctl/render_batch_linux_worker.py",
                "--", json.dumps(request, separators=(",", ":"))]
        supervise(cmd, handles, work, checkpoint, timeout)
