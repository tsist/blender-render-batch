# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare a private scene snapshot and observe the project's render scheduler."""

from fractions import Fraction
from hashlib import file_digest
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

import bpy

_TERMINAL = {"completed", "partial", "failed", "paused"}


def _write(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    deadline = time.monotonic() + 2.0
    while True:
        try:
            temp.replace(path)
            return
        except OSError as error:
            # A Blender timer may still have the previous JSON generation open.
            if getattr(error, "winerror", None) not in {5, 32, 33} or time.monotonic() >= deadline:
                raise
            time.sleep(0.015)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _linux_adapter():
    # Blender executes this file as a script. Load only its package sibling;
    # never resolve code from the project or the GUI job directory.
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location("_render_batch_linux_panel", Path(__file__).resolve().with_name("linux_panel.py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _launch_prefix(request):
    return [
        request["pwsh"], "-NoProfile", "-NonInteractive", "-File", request["launcher"],
        "--blender", bpy.app.binary_path, "--jobs-dir", request["jobs"],
        "render", "batch",
    ]


def _invoke(argv, log):
    child = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, check=False)
    with log.open("ab") as stream:
        stream.write(child.stdout + child.stderr)
    try:
        response = json.loads(child.stdout)
    except (ValueError, UnicodeError) as error:
        raise RuntimeError("批渲染调度器未返回有效回执，请查阅调度日志") from error
    if not response.get("ok"):
        detail = response.get("error") or {}
        raise RuntimeError(detail.get("message", "批渲染调度请求失败"))
    return response


def _resolution(render):
    width = render.resolution_x
    height = render.resolution_y
    divisor = math.gcd(width, height)
    unit_x, unit_y = width // divisor, height // divisor
    factor = max(1, round(divisor * render.resolution_percentage / 100))
    factor = max(factor, math.ceil(16 / min(unit_x, unit_y)))
    even_factor = 2 * math.ceil(factor / 2)
    return even_factor * unit_x, even_factor * unit_y


def _render_device(scene, mode, requested=None):
    """Freeze the device in the private snapshot before SOURCE_C5 probes it."""
    if scene.render.engine != "CYCLES":
        return {"backend": "GRAPHICS"}
    cycles = scene.cycles
    if mode not in {"GPU", "CPU", "SOURCE"}:
        raise ValueError("未知的 Cycles 设备选项")
    device = cycles.device if mode == "SOURCE" else mode
    if device == "CPU":
        if cycles.use_denoising and (cycles.denoiser == "OPTIX" or
                (mode == "SOURCE" and cycles.denoising_use_gpu)):
            raise ValueError("当前降噪需要 GPU。请选择 GPU 或在场景中改用 CPU 降噪")
        if mode != "SOURCE":
            cycles.device = "CPU"
            if cycles.use_denoising:
                cycles.denoising_use_gpu = False
        return {"backend": "CPU"}
    if device != "GPU":
        raise ValueError("当前场景使用了无法提交批渲染的 Cycles 设备")
    if cycles.use_guiding:
        raise ValueError("路径引导只支持 CPU。请选仅 CPU 或在场景中关闭路径引导")

    prefs = bpy.context.preferences.addons["cycles"].preferences
    for backend in ([requested["backend"]] if requested else ["OPTIX", "CUDA"]):
        if backend not in {"OPTIX", "CUDA"}:
            raise ValueError("此批渲染入口仅支持 OptiX 或 CUDA 显卡")
        cards = [d for d in prefs.get_devices_for_type(backend)
                 if d.type == backend and d.meets_driver_requirement
                 and (not requested or d.id == requested["id"])]
        if not cards:
            continue
        if len(cards) != 1:
            raise ValueError("请在偏好设置的 Cycles 渲染设备中勾选一张用于批渲染的显卡")
        prefs.compute_device_type = backend
        ident = cards[0].id
        for item in prefs.devices:
            item.use = item.type == backend and item.id == ident
        if prefs.get_num_gpu_devices() != 1 or prefs.has_multi_device():
            raise ValueError("无法单独启用选定的显卡")
        if cycles.use_denoising and cycles.denoiser == "OPTIX" and (
                backend != "OPTIX" or (mode == "SOURCE" and not cycles.denoising_use_gpu)):
            raise ValueError("OptiX 降噪需要 OptiX 后端和 GPU 降噪，请检查场景与偏好设置")
        if mode != "SOURCE":
            cycles.device = "GPU"
            if cycles.use_denoising:
                cycles.denoising_use_gpu = True
        if cycles.use_denoising and cycles.denoising_use_gpu:
            supported = (prefs.has_optixdenoiser_gpu_devices() if cycles.denoiser == "OPTIX"
                         else prefs.has_oidn_gpu_devices())
            if not supported:
                raise ValueError("选定的显卡不支持场景降噪算法，请检查设备或降噪设置")
        return {"backend": backend, "id": ident}
    raise ValueError("找不到可用的指定显卡。请检查 Cycles 渲染设备，或手动选择仅 CPU")


def native_manifest(document):
    """Check only the native route here. The scheduler validates and freezes each shot."""
    if (not isinstance(document, dict) or document.get("version") != "1.0"
            or document.get("backend") != "local" or not isinstance(document.get("delivery"), dict)
            or set(document) - {"version", "backend", "shots", "delivery", "cpu_threads", "min_free_mb"}):
        raise ValueError("请使用本地 1.0 批渲染清单")
    shots = document.get("shots")
    if not isinstance(shots, list) or not 1 <= len(shots) <= 32:
        raise ValueError("自研批次须包含 1–32 个镜头")
    for shot in shots:
        if (not isinstance(shot, dict) or shot.get("settings") not in ("encore", "dye", "native_shot")
                or not isinstance(shot.get("project"), str)
                or not isinstance(shot.get("expected_sha256"), str)
                or not re.fullmatch("[a-f0-9]{64}", shot["expected_sha256"])):
            raise ValueError("请逐镜提供自研渲染器保存的镜头清单及版本摘要")
        project = Path(shot["project"])
        if (not project.is_absolute() or project.suffix.lower() != ".json"
                or project.is_symlink() or not project.is_file() or project.resolve() != project):
            raise ValueError("每个自研镜头须指定已冻结 JSON 契约的绝对路径")
    return document


def _prepare(request, project):
    if request["settings"]["engine"] == "NATIVE":
        # Never assign this UI option to scene.render.engine. Native requests
        # contain data only. Tools and the launcher come from the host.
        return native_manifest(request.get("native_manifest"))
    scene = bpy.data.scenes[request["scene"]]
    layer = scene.view_layers[request["layer"]]
    choices = request["settings"]
    linux = sys.platform == "linux" and request.get("mode") == "linux-cpu-review"
    if linux:
        _linux_adapter().validate(scene, choices, request["shots"])
    if choices["engine"] != "SOURCE":
        scene.render.engine = choices["engine"]
    engine = scene.render.engine
    if engine not in {"CYCLES", "BLENDER_EEVEE"}:
        raise ValueError("请选择 Cycles 或 EEVEE 引擎")
    device = {"backend": "CPU"} if linux else _render_device(scene, choices.get("device", "GPU"), request.get("gpu"))
    if choices["samples"]:
        if engine == "CYCLES":
            scene.cycles.samples = choices["samples"]
        else:
            scene.eevee.taa_render_samples = choices["samples"]

    shots = request["shots"]
    if any(shot["first"] < max(1, scene.frame_start) or shot["last"] > scene.frame_end for shot in shots):
        raise ValueError("镜头帧段超出场景的有效范围")
    for left, right in zip(shots, shots[1:]):
        if left["last"] >= right["first"]:
            raise ValueError("镜头表须按时间排列，且镜头帧段不可交叠")
    cameras = [layer.objects.get(shot["camera"]) for shot in shots]
    if any(camera is None or camera.type != "CAMERA" for camera in cameras):
        raise ValueError("渲染相机必须位于当前视图层")
    for marker in scene.timeline_markers:
        if marker.camera and any(shot["first"] <= marker.frame <= shot["last"] for shot in shots):
            marker.camera = None
    for index, (shot, camera) in enumerate(zip(shots, cameras), start=1):
        scene.timeline_markers.new(f"批渲镜头 {index:02d}", frame=shot["first"]).camera = camera
    scene.camera = cameras[0]
    scene.frame_set(shots[0]["first"])

    passes = []
    if choices["multilayer"]:
        if choices["depth"]:
            layer.use_pass_z = True
            passes.append("Depth")
        if choices["mist"]:
            layer.use_pass_mist = True
            passes.append("Mist")
        if choices["crypto"]:
            layer.use_pass_cryptomatte_object = True
            passes.extend(f"CryptoObject{index:02d}" for index in range((layer.pass_cryptomatte_depth + 1) // 2))
        if choices["denoise"]:
            if engine != "CYCLES":
                raise ValueError("降噪辅助通道需要 Cycles")
            layer.cycles.denoising_store_passes = True
            passes.extend(("Denoising Normal", "Denoising Albedo", "Denoising Depth"))
        if choices["groups"]:
            if engine != "CYCLES" or not layer.lightgroups:
                raise ValueError("灯光分组输出需要 Cycles 和当前视图层的灯光分组")
            passes.extend(f"Combined_{group.name}" for group in layer.lightgroups)
    bpy.ops.file.pack_all()
    if bpy.ops.wm.save_as_mainfile(filepath=str(project), relative_remap=True) != {"FINISHED"}:
        raise RuntimeError("无法保存批渲染快照")
    with project.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    profile = "MASTER_EXR32" if choices["multilayer"] else "REVIEW_PNG8"
    width, height = _resolution(scene.render)
    fps = Fraction(scene.render.fps / scene.render.fps_base).limit_denominator(1001)
    common = {
        "project": str(project), "expected_sha256": digest, "scene": scene.name,
        "view_layer": layer.name, "settings": "source",
        "device": device,
        "delivery_profile": profile, "output_passes": passes, "compositor_enabled": choices["composite"],
    }
    portable = (Path(request["launcher"]).parent / "batch_cli.py").is_file()
    if portable and not linux:
        if choices["multilayer"] or choices["composite"] or fps != 24 or width * 9 != height * 16:
            raise ValueError("便携版只支持 16:9、24 fps、无合成的 PNG 审片")
    if linux or portable:
        # Both portable protocols use a fixed 1080p review profile.
        for key in ("delivery_profile","output_passes","compositor_enabled"):
            del common[key]
        width, height = 1920, 1080
    return {
        "version": "1.0", "backend": "local",
        "delivery": {"width": width, "height": height, "fps": [fps.numerator, fps.denominator],
                     "color": "SDR", "review_codec": "h264"},
        "shots": [{**common, "id": f"shot{index:02d}", "camera": shot["camera"],
                   "frame_start": shot["first"], "frame_end": shot["last"]}
                  for index, shot in enumerate(shots, start=1)],
    }


def main(request_file):
    request = _read(request_file)
    work = request_file.parent
    status_path = work / "progress.json"
    result_path = work / "result.json"
    manifest_path = work / "manifest.json"
    log = work / "scheduler.log"
    cancel = work / "cancel"
    directory = ""
    try:
        detail = "核对已冻结清单" if request["settings"]["engine"] == "NATIVE" else "准备场景快照"
        _write(status_path, {"progress": 0.08, "detail": detail})
        _write(manifest_path, _prepare(request, work / "render-ready.blend"))
        if cancel.exists():
            _write(result_path, {"ok": True, "state": "paused", "message": "已取消提交"})
            return
        _write(status_path, {"progress": 0.15, "detail": "提交批次并冻结输入"})
        if sys.platform == "linux":
            if request.get("mode") != "linux-cpu-review":
                raise ValueError("Linux 面板未显式选择本地 CPU 审片")
            _linux_adapter().supervise_submit(request, manifest_path, work, bpy.app.binary_path,
                lambda row: _write(status_path, row), lambda row: _write(result_path, row))
            return
        prefix = _launch_prefix(request)
        response = _invoke([*prefix[:-2], "--async", *prefix[-2:], "submit", "--manifest", str(manifest_path),
                            "--ffmpeg", request["ffmpeg"], "--ffprobe", request["ffprobe"]], log)
        directory = response["artifacts"]["batch_directory"]
        batch = Path(directory)
        status_file = batch / "status.json"
        cancel_sent = False
        while True:
            try:
                state = _read(status_file)
            except (FileNotFoundError, PermissionError, ValueError):
                time.sleep(0.25)
                continue
            if state["state"] in _TERMINAL:
                complete = state["state"] in {"completed", "paused", "partial"}
                _write(result_path, {"ok": complete, "state": state["state"], "batch_directory": directory,
                                     "message": state.get("message") or "批渲染已结束"})
                return
            if cancel.exists() and not cancel_sent:
                _invoke([*prefix, "cancel", batch.name], log)
                cancel_sent = True
            shots = state["shots"]
            all_frames = sum(row.get("total_frames", 0) for row in shots)
            done = sum(row.get("completed_frames", 0) for row in shots)
            _write(status_path, {"detail": "等待批次安全暂停" if cancel_sent else f"已核验 {done}/{all_frames} 帧",
                                 "progress": min(0.98, 0.15 + 0.83 * done / max(1, all_frames)),
                                 "batch_directory": directory})
            time.sleep(0.5)
    except Exception as error:
        with log.open("a", encoding="utf-8") as stream:
            traceback.print_exc(file=stream)
        _write(result_path, {"ok": False, "error": str(error), "batch_directory": directory})


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]))
