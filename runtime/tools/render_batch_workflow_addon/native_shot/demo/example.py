"""Relay, a tiny signal robot. No assets, file I/O or add-ons required.

Call build(scene) on a fresh, empty Blender scene. As a standalone script,
run blender --background --factory-startup --python example.py. The demo
becomes active in that process and can be rendered by a subsequent command.
"""

import sys
from math import cos, pi, sin, radians

import bmesh
import bpy
from mathutils import Vector


def enamel(name, rgb, roughness, metallic=0.0):
    mat = bpy.data.materials.new(name)
    shader = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    mat.diffuse_color = (*rgb, 1)
    mat.roughness = roughness
    mat.metallic = metallic
    shader.inputs["Base Color"].default_value = mat.diffuse_color
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    return mat


def build(scene):
    """Construct the tabletop set without clearing or reusing existing data."""
    if (scene.library or scene.objects or scene.collection.children or scene.camera
            or scene.sequence_editor or scene.animation_data):
        raise ValueError("Relay requires a new, empty local scene.")

    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1
    r = scene.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = 1920, 1080, 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1
    r.fps, r.fps_base = 24, 1
    r.use_border = False
    scene.frame_set(1)

    robot = bpy.data.collections.new("Relay")
    studio = bpy.data.collections.new("Studio")
    scene.collection.children.link(robot)
    scene.collection.children.link(studio)

    coral = enamel("Poppy", (.84, .061, .036), .21)
    red = enamel("Oxblood", (.33, .019, .017), .32)
    cream = enamel("Buttercream", (.97, .82, .59), .28)
    alloy = enamel("Nickel", (.45, .53, .56), .29, .84)
    brass = enamel("Honey", (.95, .51, .12), .26, .63)
    rubber = enamel("Rubber", (.022, .038, .052), .55)
    glass = enamel("Midnight", (.003, .009, .017), .14)
    iris = enamel("Lagoon", (.013, .82, .72), .19)
    white = enamel("Ice", (.81, 1, .96), .2)
    teal = enamel("Petrol", (.031, .099, .137), .48)
    blue = enamel("Pool", (.085, .21, .25), .42)

    # The dimensions below are millimetres. Each part has a local origin,
    # applied scale and its own editable mesh.
    def place(name, data, pos, group=robot):
        obj = bpy.data.objects.new(name, data)
        group.objects.link(obj)
        obj.location = Vector(pos) * .001
        return obj

    def surface(name, pos, mat, verts, faces, group=robot):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([Vector(v) * .001 for v in verts], [], faces)
        mesh.materials.append(mat)
        mesh.update()
        for poly in mesh.polygons:
            poly.use_smooth = True
        return place(name, mesh, pos, group)

    def shell(name, pos, mat, size, radius, fillet, axis=(0, -1, 0), group=robot):
        """Sweep rounded rectangles or circles through a radiused rim."""
        w, h, depth = size
        rings = []
        for side in (-1, 1):
            for j in range(7):
                a = (6-j if side < 0 else j) * pi / 12
                z = side * (depth / 2 - fillet * (1 - sin(a)))
                rad = radius - fillet * (1 - cos(a))
                if w == h == 2 * radius:
                    ring = [(rad*cos(i*pi/32), rad*sin(i*pi/32), z) for i in range(64)]
                else:
                    ring = []
                    for k, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
                        for i in range(11):
                            t = (k + i / 10) * pi / 2
                            ring.append((sx*(w/2-radius) + rad*cos(t),
                                         sy*(h/2-radius) + rad*sin(t), z))
                rings.append(ring)
        n = len(rings[0])
        verts = [v for ring in rings for v in ring]
        faces = []
        for offset in range(0, len(verts)-n, n):
            for i in range(n):
                a, b = offset+i, offset+(i+1) % n
                faces.append((a, b, b+n, a+n))
        faces.extend((tuple(reversed(range(n))), tuple(range(len(verts)-n, len(verts)))))
        obj = surface(name, pos, mat, verts, faces, group)
        for poly in obj.data.polygons[-2:]:
            poly.use_smooth = False
        obj.rotation_euler = Vector((0, 0, 1)).rotation_difference(Vector(axis)).to_euler()
        return obj

    up, front = (0, 0, 1), (0, -1, 0)

    def dial(name, pos, mat, radius, depth, fillet, axis=front, group=robot):
        return shell(name, pos, mat, (radius*2, radius*2, depth), radius,
                     fillet, axis, group)

    def ball(name, pos, mat, radius):
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=40, v_segments=24, radius=radius*.001)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        mesh.materials.append(mat)
        for poly in mesh.polygons:
            poly.use_smooth = True
        return place(name, mesh, pos)

    def link(name, start, end, mat, radius, bevel):
        a, b = Vector(start), Vector(end)
        return dial(name, (a+b)*.5, mat, radius, (b-a).length, bevel, b-a)

    # Two-piece housing with a contrasting seam and a stepped sight glass.
    shell("Rear case", (0, 31, 280), cream, (278, 172, 91), 56, 31)
    shell("Seal", (0, -10, 280), red, (279, 173, 18), 56, 7)
    shell("Hood", (0, -43, 280), coral, (282, 176, 68), 57, 25)
    shell("Trim", (0, -76, 280), cream, (242, 140, 18), 49, 8)
    shell("Visor", (0, -83, 280), glass, (231, 129, 18), 45, 8)
    for s, label in ((-1, "L"), (1, "R")):
        x = 54*s
        dial("Optic " + label, (x, -93, 283), rubber, 39, 6, 2)
        dial("Iris " + label, (x, -97, 283), iris, 32, 7, 3)
        dial("Pupil " + label, (x+4, -101, 285), glass, 20, 5, 2)
        dial("Gleam " + label, (x-4, -104, 295), white, 7, 2, .8)
        dial("Spark " + label, (x+12, -104, 281), iris, 3, 2, .8)
        shell("Signal " + label, (s*82, -93, 241), coral, (22, 6, 3), 2.9, 1)
        for part, offset, rad, thick, mat in (
                ("Socket", 139, 44, 16, rubber), ("Headphone", 150, 40, 16, alloy),
                ("Isolator", 160, 33, 12, coral), ("Hub", 166, 24, 9, cream),
                ("Fastener", 171, 11, 5, brass)):
            dial(part+" "+label, (s*offset, 7, 279), mat, rad, thick,
                 min(4, thick*.4), (s, 0, 0))

    # An offset telescoping aerial and a tiny tuning scale on the chest.
    dial("Aerial base", (-65, 16, 367), rubber, 21, 10, 3, up)
    dial("Aerial cap", (-65, 16, 375), brass, 15, 10, 3, up)
    link("Aerial", (-65, 16, 376), (-84, 16, 421), alloy, 5, 1)
    ball("Beacon", (-84, 16, 421), coral, 17)
    dial("Pivot", (0, 0, 185), rubber, 46, 28, 5, up)
    dial("Collar", (0, 0, 181), brass, 52, 9, 3, up)
    shell("Body", (0, 0, 123), cream, (174, 111, 115), 37, 29)
    shell("Waist", (0, 0, 77), red, (145, 38, 101), 17, 12)
    shell("Radio", (0, -58, 126), coral, (121, 62, 17), 18, 7)
    dial("Tuner", (-32, -68, 126), rubber, 21, 7, 3)
    dial("Knob", (-32, -73, 126), brass, 16, 9, 3)
    shell("Index", (-32, -78, 133), cream, (3, 10, 2), 1.4, .6)
    for i in range(5):
        shell(f"Vent {i+1}", (2+10*i, -67, 126), red, (5, 30, 3), 2.4, 1)

    for s, label in ((-1, "L"), (1, "R")):
        x = 51*s
        dial("Ankle "+label, (x, 0, 57), alloy, 27, 39, 5, up)
        shell("Boot "+label, (x, -15, 28), coral, (89, 123, 43), 34, 18, up)
        shell("Sole "+label, (x, -15, 7), rubber, (88, 121, 14), 33, 5, up)
        ball("Shoulder "+label, (86*s, 0, 144), rubber, 25)

    # Two articulated pincers. One folds inward, the other waves.
    for label, start, elbow, wrist, sign in (
            ("L", (-94, 0, 144), (-145, -10, 126), (-151, -45, 103), -1),
            ("R", (94, 0, 144), (187, -18, 121), (230, -50, 185), 1)):
        link("Upper arm "+label, start, elbow, alloy, 15, 4)
        ball("Hinge "+label, elbow, rubber, 23)
        dial("Pin "+label, Vector(elbow)+Vector((0, -19, 0)), brass, 12, 9, 3)
        link("Sleeve "+label, Vector(elbow).lerp(Vector(wrist), .26), wrist, coral, 25, 10)
        x, y, z = wrist
        dial("Cuff "+label, wrist, rubber, 22, 15, 4, up)
        dial("Palm "+label, (x, y, z+sign*10), alloy, 20, 15, 4, up)
        for side, finger in ((-1, "A"), (1, "B")):
            a = (x+side*10, y, z+sign*9)
            b = (x+side*25, y, z+sign*29)
            c = (x+side*19, y, z+sign*47)
            link("Grip "+label+finger, a, b, cream, 9, 3)
            ball("Joint "+label+finger, b, cream, 9)
            link("Tip "+label+finger, b, c, cream, 9, 4)

    # Floating reveal between plinth layers; the soles sit exactly at z=0.
    dial("Deck", (0, 0, -10), blue, 231, 20, 7, up, studio)
    dial("Band", (0, 0, -21), brass, 226, 6, 2, up, studio)
    dial("Base", (0, 0, -31), rubber, 221, 18, 6, up, studio)
    profile = [(-2000, -40)]
    for i in range(33):
        a = i*pi/64
        profile.append((260+520*sin(a), 480-520*cos(a)))
    profile.append((780, 1700))
    sweep = surface("Sweep", (0, 0, 0), teal,
                    [(x, y, z) for y, z in profile for x in (-2400, 2400)],
                    [(i, i+1, i+3, i+2) for i in range(0, 2*len(profile)-2, 2)], studio)
    sweep.rotation_euler.z = radians(33)

    camera = place("Hero", bpy.data.cameras.new("Hero"), (895, -1380, 550), studio)
    camera.data.lens = 53
    camera.data.clip_start = .01
    camera.rotation_euler = (Vector((.008, 0, .169))-camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = camera
    for name, direction, color, power in (
            ("01 Key", (-.55, -.86, .93), (1, .88, .73), 1.65),
            ("02 Rim", (.88, .41, .63), (.46, .81, 1), 1.15)):
        lamp = bpy.data.lights.new(name, "SUN")
        lamp.color, lamp.energy, lamp.angle = color, power, radians(12)
        obj = place(name, lamp, Vector(direction)*1000, studio)
        obj.rotation_euler = Vector(direction).to_track_quat("Z", "Y").to_euler()
    return scene


if __name__ == "__main__":
    args = sys.argv[1:sys.argv.index("--")] if "--" in sys.argv else sys.argv[1:]
    if (not bpy.app.background or "--factory-startup" not in args
            or bpy.data.filepath or bpy.data.is_dirty):
        raise RuntimeError("Run in a fresh Blender --background --factory-startup process.")
    bpy.context.window.scene = build(bpy.data.scenes.new("Relay"))
