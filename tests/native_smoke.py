# SPDX-License-Identifier: GPL-3.0-or-later
"""Run in a new background Blender after enabling Render Batch Workflow.
blender -b --offline-mode --disable-autoexec --python-exit-code 1 --python native_smoke.py -- NEW_OUTPUT_DIRECTORY
"""
from pathlib import Path
import sys

import bpy
import numpy as np


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def pixels(path, size):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        require(tuple(image.size) == size, f"Unexpected dimensions for {path}")
        data = np.empty(size[0] * size[1] * 4, dtype=np.float32)
        image.pixels.foreach_get(data)
        rgb = data.reshape(-1, 4)[:, :3].copy()
        require(np.isfinite(rgb).all() and rgb.std() > 0.025, f"Empty render: {path}")
        return rgb
    finally:
        bpy.data.images.remove(image)


def different(name, a, b):
    changed = (np.abs(a - b).max(1) > .015).mean()
    require(changed > .002, f"{name} did not affect the render")
    print("Changed pixels", name, f"{changed:.2%}")


def test(out):
    require(bpy.app.background and not bpy.data.filepath and not bpy.data.is_dirty,
            "Run in a new background Blender without a project.")
    out.mkdir(parents=True, exist_ok=False)
    original = bpy.context.scene
    members = set(original.objects)
    require(bpy.ops.native_shot.new_demo() == {"FINISHED"}, "Example operator failed")
    scene = bpy.context.scene
    require(scene != original and set(original.objects) == members, "Original scene changed")
    require(scene.render.engine == "NATIVE_SHOT", "Native Shot is not active")
    scene.render.resolution_percentage = 50
    scene.render.image_settings.file_format = "PNG"
    size = (960, 540)

    def render(name):
        scene.render.filepath = str(out / name)
        require(bpy.ops.render.render(write_still=True) == {"FINISHED"}, name)
        return pixels(out / name, size)

    base = render("relay.png")
    lamp = next(obj.data for obj in scene.objects if obj.name.startswith("01 Key"))
    energy = lamp.energy
    lamp.energy = 0.0
    different("key light", base, render("light-off.png"))
    lamp.energy = energy
    camera = scene.camera.data
    lens = camera.lens
    camera.lens = lens * .8
    different("camera", base, render("wide.png"))
    camera.lens = lens
    scene.render.engine = "BLENDER_EEVEE"
    require(scene.render_batch_ui.engine == "NATIVE", "Unexpected sidebar preset")
    require(bpy.ops.rbw.submit_from_scene() == {"FINISHED"}, "Sidebar failed")
    require(scene.render.engine == "NATIVE_SHOT", "Sidebar did not activate the engine")
    bpy.data.images["Render Result"].save_render(str(out / "panel.png"), scene=scene)
    panel = pixels(out / "panel.png", size)
    require(np.abs(panel - base).max() < .01, "Sidebar and F12 differ")
    print("Sidebar matches F12")

    # A generated checker on the UV-mapped cube exercises the second worker.
    bpy.context.window.scene = bpy.data.scenes.new("Atlas test")
    scene = bpy.context.scene
    scene.render.engine = "NATIVE_SHOT"
    size = (384, 384)
    scene.render.resolution_x, scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    bpy.ops.object.camera_add(location=(3, -6, 3))
    scene.camera = bpy.context.object
    scene.camera.rotation_euler = (-scene.camera.location).to_track_quat("-Z", "Y").to_euler()
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    mat = bpy.data.materials.new("Checker")
    if mat.node_tree is None:
        mat.use_nodes = True
    cube.data.materials.append(mat)
    texture = mat.node_tree.nodes.new("ShaderNodeTexImage")
    image = bpy.data.images.new("Grid", width=32, height=32, alpha=True, float_buffer=False)
    texture.image = image
    target = next(node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    mat.node_tree.links.new(texture.outputs["Color"], target.inputs["Base Color"])
    mask = (np.indices((32, 32)).sum(axis=0) % 2).astype(bool)
    colors = np.array([[.95, .18, .04, 1.], [.03, .72, .95, 1.]], dtype=np.float32)
    image.pixels.foreach_set(colors[mask.astype(int)].ravel())
    image.update()
    grid = render("checker.png")
    image.pixels.foreach_set(colors[(~mask).astype(int)].ravel())
    image.update()
    different("texture", grid, render("checker-inverse.png"))
    scene.frame_start, scene.frame_end = 1, 2
    cube.keyframe_insert("rotation_euler", frame=1)
    cube.rotation_euler.z = .42
    cube.keyframe_insert("rotation_euler", frame=2)
    scene.render.filepath = str(out / "turn-")
    require(bpy.ops.render.render(animation=True) == {"FINISHED"}, "Animation failed")
    frames = [pixels(Path(scene.render.frame_path(frame=i)), size) for i in (1, 2)]
    different("animation", *frames)
    print("Native Shot smoke test passed")


if __name__ == "__main__":
    test(Path(sys.argv[sys.argv.index("--") + 1]).resolve())
