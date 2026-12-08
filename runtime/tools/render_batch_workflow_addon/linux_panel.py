"""Local-only Linux panel adapter. No interpreter or CLI is inferred from a .blend."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

MODE = "linux-cpu-review"


def program(value, *, script=False):
    value = str(value or "").strip()
    if not value or not Path(value).is_absolute():
        raise ValueError("Linux 面板须明确选择 Python 解释器和本版本 batch_cli.py 的绝对路径")
    p = Path(value).resolve(strict=True)
    if not p.is_file() or (script and p.name != "batch_cli.py") or (not script and not os.access(p, os.X_OK)):
        raise ValueError("所选 Linux 解释器或 batch_cli.py 不正确")
    return str(p)


def prefix(launcher, python, blender, jobs):
    return [program(python), "-I", program(launcher, script=True), "--blender", str(blender),
            "--jobs-dir", str(jobs), "render", "batch"]


def validate(scene, choices, shots):
    engine = scene.render.engine if choices["engine"] == "SOURCE" else choices["engine"]
    if engine != "CYCLES" or scene.cycles.device != "CPU" or (scene.cycles.use_denoising and
            getattr(scene.cycles, "denoising_use_gpu", False)):
        raise ValueError("Linux 面板仅支持 CPU Cycles；请先在工作副本中明确选 CPU")
    if any(choices.get(k) for k in ("multilayer","composite")):
        raise ValueError("Linux 审片仅支持 PNG / H.264，不支持多层 EXR 或合成")
    if (scene.render.fps / scene.render.fps_base != 24 or scene.render.resolution_x * 9 != scene.render.resolution_y * 16):
        raise ValueError("Linux 审片需 24 fps、16:9")
    if not 1 <= sum(s["last"] - s["first"] + 1 for s in shots) <= 128:
        raise ValueError("Linux 审片批次最多 128 帧")
    cams = {s["camera"] for s in shots}
    if len(cams) != 1 or any(m.camera and m.camera.name not in cams for m in scene.timeline_markers):
        raise ValueError("Linux 面板每次提交一个相机，可包含多个不重叠片段；按机位分批")


def supervise_submit(request, manifest, work, blender, status_fn, result_fn, resume=None):
    """Start public foreground CLI as an owned child and keep native panel cancellation responsive."""
    argv = prefix(request["launcher"], request["python"], blender, request["jobs"])
    name = resume or uuid.uuid4().hex[:16]
    batch = Path(request["jobs"]) / "linux-frames" / name
    if resume:
        cmd = [*argv, "resume", name]
    else:
        cmd = [*argv, "submit", "--linux-cpu-review", "--linux-job-id", name, "--manifest", str(manifest),
               "--ffmpeg", request["ffmpeg"], "--ffprobe", request["ffprobe"]]
    # This helper belongs to the explicitly selected CLI distribution, not the .blend.
    wrapper = Path(request["launcher"]).resolve().parent / "runtime/tools/blenderctl/render_batch_probe_exec.py"
    if not wrapper.is_file():
        raise ValueError("所选发行包缺少 Linux 子进程监管器")
    sent = False
    with (work / "scheduler.log").open("ab") as log, (work / "submit-response.json").open("xb") as out:
        proc = subprocess.Popen([argv[0], "-I", str(wrapper), str(os.getpid()), *cmd],
                                stdin=subprocess.DEVNULL, stdout=out, stderr=log)
        try:
            while proc.poll() is None:
                statusfile = batch / "status.json"
                if statusfile.is_file():
                    st = json.loads(statusfile.read_text(encoding="utf-8"))
                    if (work / "cancel").exists() and not sent and st["state"] == "running":
                        cancelled = subprocess.run([*argv, "cancel", name], stdin=subprocess.DEVNULL,
                                                   capture_output=True, timeout=10)
                        log.write(cancelled.stdout + cancelled.stderr)
                        sent = cancelled.returncode == 0
                    end = 2 * sum(s["last"] - s["first"] + 1 for s in request["shots"])
                    count = st.get("verified_frames", 0)
                    status_fn({"progress":min(.98,.15+.83*count/max(1,end)),
                               "detail":f"已核验 {count}/{end} 帧（预览及正式）","batch_directory":str(batch)})
                time.sleep(.10)
        finally:
            if proc.returncode is None:
                proc.kill()
                proc.wait()
    reply = json.loads((work / "submit-response.json").read_text(encoding="utf-8"))
    if not (batch / "status.json").is_file():
        raise ValueError((reply.get("error") or {}).get("message", "未登记 Linux 批次"))
    state = json.loads((batch / "status.json").read_text(encoding="utf-8"))
    ok = (proc.returncode == 0 and state["state"] == "completed") or state["state"] == "paused"
    result_fn({"ok":ok, "state":state["state"], "batch_directory":str(batch), "review":state.get("review"),
               "message":state.get("message") or (reply.get("error") or {}).get("message") or state["state"]})


def atomic_local(path, row):
    tmp = path.with_name("." + uuid.uuid4().hex)
    with tmp.open("x", encoding="utf-8") as stream:
        json.dump(row, stream)
    os.replace(tmp, path)


if __name__ == "__main__":
    # The panel only starts this entry point for an already registered Linux batch.
    envelope = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    work = Path(sys.argv[1]).parent
    try:
        supervise_submit(envelope, None, work, envelope["blender"],
            lambda row: atomic_local(work / "progress.json", row),
            lambda row: atomic_local(work / "result.json", row), resume=envelope["resume"])
    except Exception as exc:
        atomic_local(work / "result.json", {"ok": False, "error": str(exc)})
        sys.exit(1)
