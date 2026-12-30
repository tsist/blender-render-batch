# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender integration for the packaged Native Shot Vulkan workers."""
import traceback

import bpy
import numpy as np

from . import engine, stage
from .scene.export import capture

ENGINE_ID = "NATIVE_SHOT"


def _frame(depsgraph, progress):
    scene = depsgraph.scene_eval
    r = scene.render
    if r.use_border or r.use_multiview:
        raise ValueError("Native Shot requires a full frame with Multi-View disabled.")
    w = r.resolution_x * r.resolution_percentage // 100
    h = r.resolution_y * r.resolution_percentage // 100
    if w * h > 4096 * 2160:
        raise ValueError("Native Shot supports up to 4096 × 2160 pixels per frame.")
    mesh, sc = capture(scene, w, h, engine=engine, depsgraph=depsgraph, texture=True)
    textured = isinstance(mesh, engine.Textured)
    sc["program"] = engine.PROGRAMS["textured" if textured else "bin"]
    sc["grid"] = scene.native_shot_grid
    if scene.native_shot_shadows and scene.camera.data.type == "PERSP":
        # The depth comparison offsets are in world units. Scale to the
        # projected shadow texel so a wide studio floor does not self-stripe.
        vertices = mesh.vertices if textured else mesh
        _, radius = stage.bounds(vertices)
        bias = min(.01, 3.0 * radius / sc["shadow_size"])
        rules = [dict(stage.default_rule(), bias=bias, radius=.85, casters=list(stage.PARTS[1:]),
                      receivers=list(stage.PARTS[1:])) for _ in sc["lamps"]]
        sc["cast"] = dict(enabled=True, rules=rules, debug=-1)
    with engine.Worker(w, h, textured=textured) as worker:
        if worker.upload(mesh) != sc["geometry"]:
            raise RuntimeError("GPU scene and evaluated geometry differ.")
        layers, meta = worker.film(sc, sc["grid"], progress=progress)
        if meta["geometry"] != sc["geometry"] or meta["frame"] != sc["frame"]:
            raise RuntimeError("GPU frame does not match the evaluated scene.")
        print("Native Shot", sc["schema"], meta["device"], f"{w}x{h}",
              "frame", meta["frame"], "samples", meta["samples"], flush=True)
    return w, h, layers


class NativeShotEngine(bpy.types.RenderEngine):
    bl_idname = ENGINE_ID
    bl_label = "Native Shot"
    bl_use_preview = False
    bl_use_postprocess = False

    def update_render_passes(self, scene, renderlayer):
        for name in stage.PLANES:
            self.register_pass(scene, renderlayer, name, 4, "RGBA", "COLOR")

    def render(self, depsgraph):
        def progress(value):
            if self.test_break():
                raise InterruptedError("Native Shot cancelled")
            self.update_progress(value)

        try:
            progress(0.0)
            self.update_stats("Native Shot", "Vulkan")
            w, h, layers = _frame(depsgraph, progress)
            progress(.99)
            for name in stage.PLANES[1:]:
                self.add_pass(name, 4, "RGBA")
            result = self.begin_result(0, 0, w, h)
            try:
                passes = result.layers[0].passes
                for name in stage.PLANES:
                    rgba = np.ascontiguousarray(layers[name][::-1])
                    out = passes[name]
                    if hasattr(out.rect, "foreach_set"):
                        out.rect.foreach_set(rgba.ravel())
                    else:
                        out.rect = rgba.reshape(-1, 4)
            except Exception:
                self.end_result(result, cancel=True)
                raise
            self.end_result(result)
            self.update_progress(1.0)
        except InterruptedError:
            return
        except Exception as exc:
            traceback.print_exc()
            self.report({"ERROR"}, str(exc))


class NS_OT_new_demo(bpy.types.Operator):
    bl_idname = "native_shot.new_demo"
    bl_label = "新建机器人示例"
    bl_description = "在独立场景中生成机器人和摄影棚，保留当前场景，可按 F12 渲染"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.window is not None and not bpy.app.is_job_running("RENDER")

    def execute(self, context):
        from .demo.example import build
        scene = build(bpy.data.scenes.new("Relay"))
        scene.render.engine = ENGINE_ID
        scene.render.image_settings.file_format = "PNG"
        scene.view_settings.view_transform = "Standard"
        scene.render_batch_ui.engine = "NATIVE"
        context.window.scene = scene
        return {"FINISHED"}


class NS_PT_settings(bpy.types.Panel):
    bl_label = "Native Shot"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "render"

    @classmethod
    def poll(cls, context):
        return context.scene and context.scene.render.engine == ENGINE_ID

    def draw(self, context):
        col = self.layout.column()
        col.prop(context.scene, "native_shot_grid")
        col.prop(context.scene, "native_shot_shadows")
        col.label(text="NVIDIA  ·  Vulkan 1.3")
        col.operator("native_shot.new_demo", icon="ADD")


_CLASSES = (NativeShotEngine, NS_OT_new_demo, NS_PT_settings)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.native_shot_grid = bpy.props.IntProperty(
        name="采样网格", min=1, max=8, default=2, description="每个像素沿每轴的采样数")
    bpy.types.Scene.native_shot_shadows = bpy.props.BoolProperty(
        name="投影阴影", default=True, description="使用透视相机时开启逐灯阴影")


def unregister():
    del bpy.types.Scene.native_shot_shadows
    del bpy.types.Scene.native_shot_grid
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
