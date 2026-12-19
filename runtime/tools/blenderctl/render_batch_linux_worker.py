"""Executed inside the private Blender namespace; never opens an original project."""
import json
from pathlib import Path
import sys

import bpy
sys.path.insert(0, "/runtime/tools/blenderctl")
from source_render_settings import assert_source_preservable, capture_source

r = json.loads(sys.argv[sys.argv.index("--") + 1])
shot = r["shot"]
project = Path("/input") / r["project"]
if Path(bpy.data.filepath) != project:
    raise ValueError("Blender did not open the frozen input")
# Reject unresolved or nondeclared externals instead of accepting pink or empty outputs.
permitted = {Path("/input") / rel for rel in r["members"]}
# Blender also enumerates editor-only factory brush weak references on an ordinary
# startup cube. Ignore exactly a declared ESSENTIALS brush with no file-using ID.
strong = {Path(bpy.path.abspath(v, library=obj.library)).resolve()
          for obj, paths in bpy.data.file_path_map(include_libraries=True).items() for v in paths}
brushes = set()
for editor_scene in bpy.data.scenes:
    for mode in ("gpencil_paint", "gpencil_sculpt_paint", "gpencil_vertex_paint", "gpencil_weight_paint",
                 "image_paint", "sculpt", "vertex_paint", "weight_paint"):
        brush = getattr(getattr(editor_scene.tool_settings, mode, None), "brush_asset_reference", None)
        if brush and brush.asset_library_type == "ESSENTIALS":
            path, sep, _ = brush.relative_asset_identifier.partition(".blend/Brush/")
            if sep and path.startswith("brushes/"):
                brushes.add("/datafiles/assets/" + path + ".blend")
for name in bpy.utils.blend_paths(absolute=True, packed=False):
    if Path(name).resolve() not in strong and any(name.endswith(suffix) for suffix in brushes):
        continue
    if name and (Path(name).resolve() not in permitted or not Path(name).is_file()):
        raise ValueError(f"External path absent from the frozen input manifest: {name!r}")
scene = bpy.data.scenes[shot["scene"]]
layer = scene.view_layers[shot["view_layer"]]
camera = layer.objects.get(shot["camera"])
start, end = shot["frame_start"], shot["frame_end"]
still_samples = r.get("cpu_still_samples")
still = still_samples is not None
if still and (type(still_samples) is not int or not 1 <= still_samples <= 256
             or start != end or shot["settings"] != "cycles_cpu_still"):
    raise ValueError("Invalid explicit CPU still profile")
if (not camera or camera.type != "CAMERA" or not scene.frame_start <= start <= end <= scene.frame_end
    or (not still and (scene.render.fps / scene.render.fps_base != 24
        or scene.render.resolution_x * 9 != scene.render.resolution_y * 16))):
    raise ValueError("Scene, camera, range, frame rate or aspect does not meet this shot")
if still:
    scene.frame_set(start)
    source_engine = scene.render.engine
    # Only this opt-in profile changes the engine in this private Blender process.
    # Evaluate its actual frame first; keep camera, view transform, resources and scene guards.
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = still_samples
    scene.cycles.use_denoising = False
    # Layer-specific sampling can otherwise override the declared per-pixel budget.
    layer.samples = 0
assert_source_preservable(scene, layer, camera, (start, end))
source = capture_source(scene, layer)
if (source["engine"] != "CYCLES" or scene.cycles.device != "CPU" or
    (scene.cycles.use_denoising and getattr(scene.cycles, "denoising_use_gpu", False)) or
    source["effective"]["display_device"] != "sRGB"):
    raise ValueError("Linux frame worker accepts CPU Cycles with SDR/sRGB and no GPU denoising")
identity = {"build": bpy.app.build_hash.decode(), "source_settings": source}
if still:
    identity["profile"] = {"name": "cycles_cpu_still", "saved_engine": source_engine,
                           "effective_engine": scene.render.engine, "device": scene.cycles.device,
                           "samples": scene.cycles.samples, "denoising": False}
if r["operation"] == "frame":
    if identity != r["identity"]:
        raise ValueError("Frame worker settings differ from the frozen probe")
    if not still:
        scene.frame_set(r["frame"])
    # SOURCE_V1 allows a compatible marker-selected camera, not arbitrary overrides.
    scene.camera = camera
    scene.render.resolution_x, scene.render.resolution_y = r["size"]
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.filepath = "/work/frame.png"
    bpy.ops.render.render(scene=scene.name, layer=layer.name, write_still=True)
elif r["operation"] != "probe":
    raise ValueError("Unknown worker operation")
Path("/work/identity.json").write_text(json.dumps(identity), encoding="utf-8")
