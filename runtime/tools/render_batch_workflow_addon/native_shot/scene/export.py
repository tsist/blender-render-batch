"""Capture the active evaluated Blender scene without saving or changing it.

capture(scene, width, height) returns a packed NativeShot/1 triangle array
and JSON-compatible metadata. Passing the renderer module as engine validates
its push constants and light buffer. With texture=True, direct base-colour
images use the NativeShot/2 atlas and engine.Textured.

The fallback dependency graph is the active viewport graph. A RenderEngine
should pass its own render depsgraph to include render-only objects/modifiers.
"""

import hashlib
import json
import math

import bpy
import numpy as np


_PARTS = ("stage", "skin", "eye", "hair", "cloth", "metal", "emission", "ink",
          "trim", "prop", "back_hair", "nose", "neck", "eye_shadow", "lashes",
          "brow", "mouth")
_CORRECT = np.array(((1, 0, 0, 0), (0, -1, 0, 0), (0, 0, .5, .5), (0, 0, 0, 1)))
_MAX_CORNERS = 24_000_000
_MAX_WORDS = 30 * 1024 ** 2


def _require(test, message):
    if not test:
        raise ValueError(message)


def _canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _array(items, field, columns=1, dtype="<i4"):
    values = np.empty(len(items) * columns, dtype=dtype)
    items.foreach_get(field, values)
    return values.reshape(-1, columns) if columns > 1 else values


def _srgb(rgb):
    return np.where(rgb <= .0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - .055)


def _source(port, kind, output):
    links = port.links
    _require(len(links) == 1 and links[0].is_valid and not links[0].is_muted
             and links[0].from_node.type == kind and not links[0].from_node.mute
             and links[0].from_socket.identifier == output,
             f"Expected direct {kind} {output} connection to {port.node.name}.{port.name}")
    return links[0].from_node


class _Palette:
    def __init__(self, texture):
        self.texture = texture
        self.materials = {}
        self.colors = {}
        self.images = []
        self.words = 1

    def _image(self, node, mat, alpha):
        im = node.image
        _require(node.projection == "FLAT" and node.extension == "REPEAT"
                 and node.interpolation == "Linear" and not node.inputs["Vector"].is_linked,
                 f"{mat.name}: use the active render UV, flat mapping, Repeat and Linear filtering")
        _require(im and im.source in ("FILE", "GENERATED")
                 and im.colorspace_settings.name == "sRGB" and not im.is_float
                 and im.alpha_mode in ("STRAIGHT", "CHANNEL_PACKED", "NONE"),
                 f"{mat.name}: expected a byte sRGB image with straight or packed channels")
        w, h = im.size
        self.words += w * h + 4
        _require(0 < w <= 8192 and 0 < h <= 8192 and len(im.pixels) == 4 * w * h,
                 f"{mat.name}: missing image or invalid dimensions (maximum 8192 per side)")
        _require(len(self.images) < 64 and self.words <= _MAX_WORDS, "Atlas exceeds 64 slots or 120 MiB")
        # Blender exposes the byte image buffer bottom row first, in source space.
        raw = np.empty(w * h * 4, dtype="<f4")
        im.pixels.foreach_get(raw)
        pixels = np.rint(raw * 255).astype("u1").view("<u4")
        flags = (2 if alpha else 0) | (0 if mat.use_backface_culling else 4)
        self.images.append((w, h, flags, pixels))
        return len(self.images)

    def atlas(self):
        n = len(self.images)
        data = np.empty(self.words, dtype="<u4")
        data[0] = n
        pos = 1 + 4 * n
        for i, (width, height, flags, pixels) in enumerate(self.images):
            data[1 + 3*i:4 + 3*i] = [pos, width, height]
            data[1 + 3*n + i] = flags
            data[pos:pos + len(pixels)] = pixels
            pos += len(pixels)
        return data

    def read(self, mat):
        if mat is None:
            return [.8, .8, .8, _PARTS.index("cloth")]
        name = mat.name_full
        if name in self.colors:
            return self.colors[name]
        rgb = list(mat.diffuse_color[:3])
        metal, rough = mat.metallic, mat.roughness
        image = None
        use_alpha = False
        if mat.node_tree:
            outputs = [node for node in mat.node_tree.nodes
                       if node.type == "OUTPUT_MATERIAL" and node.is_active_output]
            _require(len(outputs) == 1, f"{name}: expected one active material output")
            ports = _source(outputs[0].inputs["Surface"], "BSDF_PRINCIPLED", "BSDF").inputs
            _require(not any(ports[k].is_linked for k in ("Metallic", "Roughness")),
                     f"{name}: metallic and roughness must be constants")
            metal, rough = [ports[k].default_value for k in ("Metallic", "Roughness")]
            base = ports["Base Color"]
            if base.is_linked:
                image = _source(base, "TEX_IMAGE", "Color")
                _require(self.texture, f"{name}: pass texture=True to enable image textures")
                rgb = [1., 1., 1.]
            else:
                rgb = list(base.default_value[:3])
            alpha = ports["Alpha"]
            if alpha.is_linked:
                _require(image and _source(alpha, "TEX_IMAGE", "Alpha") == image,
                         f"{name}: alpha must come from the same base colour image")
                use_alpha = True
            else:
                _require(alpha.default_value == 1., f"{name}: constant alpha must be opaque")
        _require(0 <= min(rgb) <= max(rgb) <= 1, f"{name}: base colour outside SDR range")
        family = mat.get("shot_family", "metal" if metal >= .5 else "prop" if rough < .24 else "cloth")
        _require(family in _PARTS[1:], f"{name}: unknown shot_family {family}")
        info = dict(rgb=rgb, metal=metal, rough=rough, family=family)
        if image:
            slot = self._image(image, mat, use_alpha)
            info.update(slot=slot, alpha="BLEND" if use_alpha else "OPAQUE")
            color = [0., 0., -float(slot)]
        else:
            color = _srgb(np.array(rgb)).tolist()
        self.materials[name] = info
        self.colors[name] = color + [_PARTS.index(family)]
        return self.colors[name]


def _corners(obj, mesh, matrix, palette, layout, remaining):
    tri = mesh.loop_triangles
    _require(3 * len(tri) <= remaining, "More than 24 million evaluated triangle corners")
    loops = _array(mesh.loops, "vertex_index")
    ids = _array(tri, "loops", 3)
    faces = _array(tri, "polygon_index")
    materials = _array(mesh.polygons, "material_index")
    layout.update(_canonical([len(mesh.vertices), len(loops), len(tri), len(materials)]))
    for part in (loops, ids, faces, materials):
        layout.update(part)
    # Mirrored instances need reversed winding when testing back faces.
    rot = np.asarray(matrix)[:3, :3]
    det = np.linalg.det(rot)
    _require(det != 0, f"{obj.name}: singular transform")
    ids = (ids[:, [0, 2, 1]] if det < 0 else ids).ravel()
    co = _array(mesh.vertices, "co", 3, "<f4")
    norm = _array(mesh.corner_normals, "vector", 3, "<f4")
    _require(len(norm) == len(loops), f"{obj.name}: missing corner normals")
    positions = co @ rot.T.astype("<f4") + np.asarray(matrix.translation, dtype="<f4")
    normals = norm @ np.linalg.inv(rot).astype("<f4")
    normals /= np.maximum(1.e-12, np.linalg.norm(normals, axis=1, keepdims=True))
    result = np.empty((len(ids), 10), dtype="<f4")
    result[:, :3] = positions[loops[ids]]
    result[:, 3:6] = normals[ids]
    slots = [slot.material for slot in obj.material_slots] or [None]
    colors = np.empty((len(slots), 4), dtype="<f4")
    for index in np.unique(materials):
        _require(0 <= index < len(slots), f"{obj.name}: invalid material index {index}")
        colors[index] = palette.read(slots[index])
    result[:, 6:] = np.repeat(colors[materials[faces]], 3, axis=0)
    painted = result[:, 8] < 0
    if painted.any():
        layer = next((layer for layer in mesh.uv_layers if layer.active_render), None)
        _require(layer and len(layer.uv) == len(loops), f"{obj.name}: missing evaluated render UV")
        uv = _array(layer.uv, "vector", 2, "<f4")
        result[painted, 6:8] = uv[ids[painted]]
    return result


def _camera(dg, width, height):
    scene = dg.scene_eval
    r = scene.render
    cam = scene.camera
    _require(cam and cam.type == "CAMERA" and cam.data.type in ("PERSP", "ORTHO"),
             "Set an active perspective or orthographic camera")
    world = cam.matrix_world.normalized()
    proj = cam.calc_matrix_camera(dg, x=width, y=height, scale_x=r.pixel_aspect_x,
                                  scale_y=r.pixel_aspect_y)
    vp = _CORRECT @ np.asarray(proj) @ np.asarray(world.inverted())
    return dict(camera=cam.name, vp=vp.astype("<f4").tolist(), view=list(world.col[2].xyz.normalized()))


def _head_basis(dg):
    scene = dg.scene_eval
    anchor = scene.get("shot_head_object", "")
    bone = scene.get("shot_head_bone", "")
    if not anchor:
        _require(not bone, "Set shot_head_object before shot_head_bone")
        return np.eye(3).tolist()
    rig = dg.objects.get(anchor)
    _require(rig, f"Missing evaluated head anchor {anchor}")
    matrix = rig.matrix_world
    if bone:
        _require(rig.type == "ARMATURE" and bone in rig.pose.bones, f"Missing head bone {bone}")
        matrix = matrix @ rig.pose.bones[bone].matrix
    rotation = matrix.to_quaternion().normalized().to_matrix()
    return [list(row) for row in rotation.transposed()]


def _lighting(scene, lamps, center):
    _require(len(lamps) <= 8, "At most eight visible lights are supported")
    lights = dict(key=[-.65, -.73, .68], power=float(scene.get("shot_key", .76)),
                  fill=[0., .38, .72], fill_parts=0, environment=.5, env_parts=1 << 5,
                  threshold=.16, ink=float(scene.get("shot_ink", .64)), through=.66, eye_shadow=.45)
    look = dict(tint=[1., 1., 1.], tint_parts=[], protect=["eye", "brow", "lashes", "eye_shadow"],
                lights=[])
    sources = []
    for i, (name, lamp, world) in enumerate(sorted(lamps, key=lambda item: item[0])):
        pos = list(world.translation)
        direction = list(world.col[2].xyz.normalized())
        if lamp.type == "POINT":
            # The stage has no omnidirectional primitive. Aim from the bounds
            # centre towards the point, retaining the directional cel response.
            delta = np.asarray(pos) - center
            if np.linalg.norm(delta) > 1.e-8:
                direction = (delta / np.linalg.norm(delta)).tolist()
        color, energy = list(lamp.color), float(lamp.energy)
        sources.append([name, lamp.type, pos, direction, color, energy])
        group, gain = lamp.get("shot_group", i % 2), lamp.get("shot_multiplier", 1.)
        _require(type(group) is int and group in (0, 1) and 0 <= gain <= 3 and energy >= 0,
                 f"{name}: invalid light group, multiplier or power")
        light = dict(group=("Key", "Rim")[group], color=color, direction=direction,
                     power=gain * energy / (1 + energy / 8.), gains=[.23, .14, .15],
                     position=None, angle=38., softness=.52)
        if lamp.type == "SPOT":
            _require(scene.camera.data.type == "PERSP", "Spot lights require a perspective camera")
            light.update(position=pos, angle=math.degrees(lamp.spot_size), softness=lamp.spot_blend)
        regions = {"cloth": ["cloth"], "trim": ["metal", "trim", "prop"],
                   "hair": ["hair", "back_hair"], "skin": ["skin", "neck"]}
        for term in ("diffuse", "glint", "rim"):
            light[term] = [part for region, parts in regions.items()
                           if lamp.get(f"shot_{region}_{term}", region in ("cloth", "trim"))
                           for part in parts]
        look["lights"].append(light)
    return dict(lights=lights, lamps=sources, stage=look)


def _included(layer):
    if not layer.exclude and not layer.collection.hide_render:
        yield from layer.collection.objects
        for child in layer.children:
            yield from _included(child)


def capture(scene, width, height, *, depsgraph=None, engine=None, texture=False):
    """Return the evaluated triangle stream and renderer metadata for this frame."""
    _require(all(type(n) is int and 16 <= n <= 4096 for n in (width, height)),
             "Width and height must be integers in 16..4096")
    if texture:
        _require(callable(getattr(engine, "Textured", None)) and callable(getattr(engine, "sha", None)),
                 "texture=True requires a renderer with Textured and sha support")
    dg = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    _require(dg.scene == scene.original, "Pass a dependency graph for the requested scene")
    s = dg.scene_eval
    camera = _camera(dg, width, height)
    included = {obj.original for obj in _included(dg.view_layer.layer_collection)}
    palette = _Palette(texture)
    layout = hashlib.sha256()
    chunks, bindings, lamps = [], [], []
    remaining = _MAX_CORNERS
    for inst in dg.object_instances:
        obj = inst.object
        root = inst.parent if inst.is_instance and inst.parent else obj
        if not inst.show_self or obj.hide_render or root.hide_render or root.original not in included:
            continue
        if obj.type == "LIGHT":
            lamps.append((obj.name_full, obj.data, inst.matrix_world.copy()))
            continue
        if obj.type in ("CAMERA", "EMPTY", "ARMATURE", "LIGHT_PROBE", "SPEAKER") or not obj.visible_camera:
            continue
        # Blender also emits a converted mesh instance for each curve/text.
        if (inst.is_instance and root.type in ("FONT", "CURVE", "SURFACE")
                and obj.type == "MESH" and root.name == obj.name):
            continue
        _require(obj.type in ("MESH", "FONT", "CURVE", "SURFACE"),
                 f"{obj.name}: convert {obj.type} to mesh first")
        mesh = obj.data if obj.type == "MESH" else obj.to_mesh()
        try:
            if not mesh or not mesh.loop_triangles:
                continue
            chunks.append(_corners(obj, mesh, inst.matrix_world, palette, layout, remaining))
            remaining -= len(chunks[-1])
            bindings.append([obj.name_full, obj.type, obj.data.name_full, list(inst.persistent_id),
                             [slot.material.name_full if slot.material else None for slot in obj.material_slots]])
        finally:
            if obj.type != "MESH":
                obj.to_mesh_clear()
    _require(chunks, "No visible triangles in the evaluated view layer")
    vertices = chunks[0] if len(chunks) == 1 else np.concatenate(chunks)
    chunks.clear()
    _require(np.isfinite(vertices).all(), "Non-finite geometry or material attributes")
    p = vertices[:, :3]
    center = (p.min(axis=0).astype(float) + p.max(axis=0)) * .5
    digest = getattr(engine, "sha", _sha)
    sc = dict(schema="NativeShot/1", program=getattr(engine, "PROGRAM", ""), size=[width, height],
              frame=s.frame_current, scene=s.name, view_layer=dg.view_layer.name,
              asset=_sha(_canonical(bindings)), topology=layout.hexdigest(),
              evaluated_topology=layout.hexdigest(), positions=digest(np.ascontiguousarray(p)),
              materials=palette.materials, grid=4, shadow_size=2048, overlay=0, blink=0.,
              shadow=dict(mode="off", lines=True), group_gain=[1., 1.],
              world_to_head=_head_basis(dg), **camera, **_lighting(s, lamps, center))
    mesh = vertices
    if palette.images:
        atlas = palette.atlas()
        mesh = engine.Textured(vertices, atlas)
        sc.update(schema="NativeShot/2", atlas=digest(atlas))
    sc["geometry"] = digest(mesh)
    if engine is not None:
        engine.constants(sc, sc["lights"])
        engine.stage.pack(sc)
    _canonical(sc)
    return mesh, sc
