# SPDX-License-Identifier: GPL-3.0-or-later
"""批渲染提交、交付通道与续跑侧栏。"""

import json
from pathlib import Path
import shutil
import sys
import tempfile

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, PointerProperty, StringProperty

from . import _directory_property, _draw_batch, _draw_controls, _linux_selected, _linux_python, _linux_enabled
from . import _draw_recovery, _jobs_root_property, _launcher_file, _launcher_property, _text, refresh
from ._ui_kit import (
    BackgroundJobRunner, HUDManager, IconPack, SidebarDock, draw_brand_header, ensure_object_mode,
    get_theme, primary_button, progress_card, prop_column, section_panel, status_banner,
)

DOMAIN = "render-batch"
THEME = get_theme(DOMAIN)
_ICONS = IconPack(DOMAIN)
_RUNNER = BackgroundJobRunner(DOMAIN)
_PROPERTY = "render_batch_ui"
_cancel_request = None


class RBW_PG_workbench(bpy.types.PropertyGroup):
    engine: EnumProperty(name="渲染引擎", items=(
        ("SOURCE", "沿用场景", ""), ("BLENDER_EEVEE", "EEVEE", ""), ("CYCLES", "Cycles", ""),
    ))
    scope: EnumProperty(name="帧范围", items=(
        ("STILL", "代表帧", "试渲当前帧"), ("SEQUENCE", "镜头序列", "有镜头表时依镜头表提交"),
    ), default="STILL")
    samples: IntProperty(name="覆盖采样数", min=0, max=4096, default=0,
                         description="设为 0 时沿用每个场景的采样设置")
    multilayer: BoolProperty(name="输出多层 EXR")
    depth: BoolProperty(name="Z 深度")
    mist: BoolProperty(name="雾效")
    crypto: BoolProperty(name="物体 Cryptomatte")
    denoise: BoolProperty(name="降噪辅助通道")
    groups: BoolProperty(name="灯光分组")
    composite: BoolProperty(name="应用场景合成")
    last_report: StringProperty()
    last_report_kind: StringProperty(default="INFO")


def _tools(manager):
    launcher = _launcher_file(manager)
    if sys.platform == "linux":
        python = _linux_selected(manager)
        if launcher is None:
            raise ValueError("请明确选择本机已验证发行包中的 batch_cli.py")
        ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            raise ValueError("Linux 审片需本机 FFmpeg 和 FFprobe")
        return launcher, python, Path(ffmpeg).resolve(), Path(ffprobe).resolve()
    if launcher is None:
        raise ValueError("请在批次管理中选择项目的 blenderctl.ps1")
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        raise ValueError("找不到 PowerShell 7")
    bins = (launcher.parent / "tools" / "ffmpeg").glob("*/bin")
    for folder in bins:
        ffmpeg, ffprobe = folder / "ffmpeg.exe", folder / "ffprobe.exe"
        if ffmpeg.is_file() and ffprobe.is_file():
            return launcher, pwsh, ffmpeg, ffprobe
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if ffmpeg and ffprobe:
        return launcher, pwsh, ffmpeg, ffprobe
    raise ValueError("找不到批渲染所需的 FFmpeg 和 FFprobe")


def _report(scene, message, kind):
    settings = getattr(scene, _PROPERTY)
    settings.last_report = message
    settings.last_report_kind = kind


def start_linux_resume(context, batch, jobs, launcher, python):
    """Keep recovery under the same cancellable, observable panel runner as submit."""
    global _cancel_request
    if _RUNNER.running:
        raise ValueError("面板已有活跃批次")
    from . import read_batch_launch
    rows = read_batch_launch(batch)["shots"]
    if not rows:
        raise ValueError("找不到冻结的镜头清单")
    parent = jobs / "gui-submissions"
    parent.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(prefix="resume-", dir=parent))
    request = {"launcher": str(launcher), "python": python, "blender": bpy.app.binary_path,
               "jobs": str(jobs), "resume": batch.name,
               "shots": [{"first": r["frame_start"], "last": r["frame_end"]} for r in rows]}
    req = job / "request.json"
    req.write_text(json.dumps(request), encoding="utf-8")
    scene_name = context.scene.name
    def done(ok, result):
        refresh(str(batch))
        scene = bpy.data.scenes.get(scene_name)
        if scene is not None:
            _report(scene, result.get("message") or result.get("error") or "续跑已结束",
                    "WARN" if result.get("state") == "paused" else "OK" if ok else "ERROR")
    _RUNNER.start([python,"-I",str(Path(__file__).with_name("linux_panel.py")),str(req)],
                  label="Linux 续跑", status_file=job / "progress.json", result_file=job / "result.json",
                  on_complete=done)
    _cancel_request = job / "cancel"


class RBW_OT_submit(bpy.types.Operator):
    bl_idname = "rbw.submit_from_scene"
    bl_label = "提交后台批渲"
    bl_description = "从当前场景或镜头表创建独立快照并提交后台批渲染"

    def execute(self, context):
        global _cancel_request
        scene = context.scene
        manager = context.window_manager
        settings = getattr(scene, _PROPERTY)
        if _RUNNER.running:
            return {"CANCELLED"}
        try:
            launcher, pwsh, ffmpeg, ffprobe = _tools(manager)
            jobs_text = getattr(manager, _jobs_root_property)
            jobs = Path(bpy.path.abspath(jobs_text)).resolve() if jobs_text else launcher.parent / "runtime" / "blenderctl" / "jobs"
            jobs.mkdir(parents=True, exist_ok=True)
            run_parent = jobs / "gui-submissions"
            run_parent.mkdir(exist_ok=True)
            job = Path(tempfile.mkdtemp(prefix="render-", dir=run_parent))
            snapshot = job / "scene.blend"
            with ensure_object_mode(context):
                if bpy.ops.wm.save_as_mainfile(filepath=str(snapshot), copy=True, relative_remap=True) != {"FINISHED"}:
                    raise RuntimeError("无法保存当前工作快照")

            shot_table = getattr(scene, "camera_live_shots", ())
            if settings.scope == "STILL":
                frame = min(scene.frame_end, max(scene.frame_current, scene.frame_start))
                shots = [(scene.camera, frame, frame)]
            elif shot_table:
                shots = [(shot.camera, shot.first, shot.last) for shot in shot_table]
            else:
                shots = [(scene.camera, scene.frame_start, scene.frame_end)]
            if not 1 <= len(shots) <= 32 or any(camera is None or first > last for camera, first, last in shots):
                raise ValueError("请检查镜头表的相机和起止帧。单批支持 1–32 个镜头")

            request_path, status_path, result_path = (job / name for name in ("request.json", "progress.json", "result.json"))
            request = {
                "scene": scene.name, "layer": context.view_layer.name,
                "settings": {field: getattr(settings, field) for field in (
                    "engine", "samples", "multilayer", "depth", "mist", "crypto", "denoise", "groups", "composite",
                )},
                "shots": [{"camera": camera.name, "first": first, "last": last} for camera, first, last in shots],
                "jobs": str(jobs), "launcher": str(launcher), "pwsh": str(pwsh),
                "ffmpeg": str(ffmpeg), "ffprobe": str(ffprobe),
            }
            if sys.platform == "linux":
                from .linux_panel import validate
                request["mode"] = "linux-cpu-review"
                request["python"] = request.pop("pwsh")
                validate(scene, request["settings"], request["shots"])
            request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            scene_name = scene.name

            def complete(ok, result):
                target = bpy.data.scenes.get(scene_name)
                directory = result.get("batch_directory")
                if directory:
                    setattr(manager, _directory_property, directory)
                    refresh(directory)
                if target is not None:
                    state = result.get("state")
                    kind = "WARN" if state in {"paused", "partial"} else "OK" if ok else "ERROR"
                    _report(target, result.get("message") or result.get("error") or "后台批渲染未返回结果", kind)

            _RUNNER.start(
                [bpy.app.binary_path, "--background", "--factory-startup", "--offline-mode", *(["--disable-autoexec"] if sys.platform == "linux" else []), str(snapshot),
                 "--python-exit-code", "1", "--python", str(Path(__file__).with_name("batch_worker.py")),
                 "--", str(request_path)],
                label="批渲染", status_file=status_path, result_file=result_path, on_complete=complete,
            )
            _cancel_request = job / "cancel"
            setattr(manager, _launcher_property, str(launcher))
            setattr(manager, _jobs_root_property, str(jobs))
            _report(scene, "正在准备批渲染", "RUNNING")
            return {"FINISHED"}
        except (OSError, RuntimeError, ValueError) as error:
            _report(scene, str(error), "ERROR")
            return {"CANCELLED"}


class RBW_OT_cancel_gui(bpy.types.Operator):
    bl_idname = "rbw.pause_gui_batch"
    bl_label = "暂停批渲"
    bl_description = "请求暂停批次并保留已经核验的输出帧"

    def execute(self, context):
        if not _RUNNER.running or _cancel_request is None:
            return {"CANCELLED"}
        try:
            _cancel_request.touch(exist_ok=True)
        except OSError as error:
            _report(context.scene, f"无法提交暂停请求：{error}", "ERROR")
            return {"CANCELLED"}
        _report(context.scene, "已请求暂停，等待当前工作安全结束", "RUNNING")
        return {"FINISHED"}


class RBW_PT_batch_status(bpy.types.Panel):
    bl_idname = "RBW_PT_batch_status"
    bl_label = ""
    bl_space_type = THEME.editor_space
    bl_region_type = "UI"
    bl_category = THEME.tab_label
    bl_options = {"HEADER_LAYOUT_EXPAND"}

    def draw_header(self, context):
        draw_brand_header(self.layout, DOMAIN, _ICONS, fallback_icon="RENDER_ANIMATION")

    def draw(self, context):
        from . import _cached

        layout = self.layout
        manager = context.window_manager
        scene = context.scene
        settings = getattr(scene, _PROPERTY)
        if _RUNNER.running:
            progress_card(layout, DOMAIN, _ICONS, text=_RUNNER.detail or _RUNNER.label,
                          factor=_RUNNER.progress, cancel_operator="rbw.pause_gui_batch")
            status = _RUNNER._read_json(_RUNNER._status_file) or {}
            directory = status.get("batch_directory")
            if directory:
                layout.label(text=f"当前批次 {Path(directory).name}")
        shots = getattr(scene, "camera_live_shots", ())
        if settings.scope == "SEQUENCE" and shots:
            layout.label(text=f"镜头表 · {len(shots)} 镜", icon="CAMERA_DATA")
        else:
            prop_column(layout).prop(scene, "camera", text="渲染相机")
        layout.prop(settings, "scope", expand=True)
        props = prop_column(layout)
        props.prop(settings, "engine")
        props.prop(settings, "samples")
        if sys.platform == "linux":
            props.prop(manager, _launcher_property, text="batch_cli.py")
            props.prop(manager, _linux_python, text="Python 解释器")
            props.prop(manager, _linux_enabled)
        primary_button(layout, "rbw.submit_from_scene", "提交后台批渲",
                       icon_value=_ICONS.action_id("batch_submit"),
                       enabled=not _RUNNER.running and bool(scene.camera or (settings.scope == "SEQUENCE" and shots)))

        _, body = section_panel(layout, "rbw_passes", "分层 EXR 与审片",
                                icon_value=_ICONS.action_id("exr_passes"), default_closed=True)
        if body is not None:
            body.prop(settings, "multilayer")
            if settings.multilayer:
                for field in ("depth", "mist", "crypto", "denoise", "groups"):
                    body.prop(settings, field)
            body.prop(settings, "composite")
            body.label(text="随批次生成 H.264 审片", icon="FILE_MOVIE")
        _, body = section_panel(layout, "rbw_monitor", "批次监控与镜头结果",
                                icon_value=_ICONS.action_id("batch_monitor"), default_closed=True)
        selected = _text(getattr(manager, _directory_property))
        status = _cached.get("status") if _cached.get("input") == selected else None
        if body is not None:
            _draw_controls(body, manager)
            if selected and _cached.get("input") == selected:
                _draw_batch(body, context, _cached)
        _, body = section_panel(layout, "rbw_recovery", "续跑与失败补算",
                                icon_value=_ICONS.action_id("batch_resume"), default_closed=True)
        if body is not None:
            if status and status.get("state") in {"paused", "partial", "failed"}:
                _draw_recovery(body, manager, status["state"], _cached)
            else:
                body.prop(manager, _launcher_property, text="批次启动器")
                body.label(text="选择待继续的批次后即可补算", icon="INFO")
        status_banner(layout, context, settings.last_report, kind=settings.last_report_kind, icon_pack=_ICONS)


_CLASSES = (RBW_PG_workbench, RBW_OT_submit, RBW_OT_cancel_gui, RBW_PT_batch_status)


def register():
    _ICONS.register()
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    setattr(bpy.types.Scene, _PROPERTY, PointerProperty(type=RBW_PG_workbench))
    SidebarDock.register_plugin(DOMAIN, _ICONS.icons_dir)


def unregister():
    if _RUNNER.running and _cancel_request is not None:
        _cancel_request.touch(exist_ok=True)
    _RUNNER.cleanup()
    SidebarDock.unregister_plugin(DOMAIN)
    HUDManager.clear(DOMAIN)
    delattr(bpy.types.Scene, _PROPERTY)
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    _ICONS.unregister()
