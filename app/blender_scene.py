"""Runs inside Blender: blender -b --factory-startup -P blender_scene.py -- spec.json out_prefix
Builds a looping 3D shot from plain data. The AI never supplies code, only shapes and motions."""
import json
import math
import sys

import bpy

spec_path, out = sys.argv[sys.argv.index("--") + 1:][:2]
spec = json.load(open(spec_path))
RGB = {"blue": (.05, .25, .9), "orange": (1, .3, .03), "green": (.05, .6, .2), "red": (.85, .04, .05), "yellow": (1, .65, .03),
       "purple": (.35, .08, .8), "white": (.9, .9, .9), "gray": (.25, .27, .3)}

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
N = spec["frames"]
sc.frame_start, sc.frame_end = 1, N
sc.render.fps = spec["fps"]
sc.render.resolution_x, sc.render.resolution_y = spec["width"], spec["height"]
sc.render.engine = "CYCLES"
sc.cycles.samples = spec["samples"]
sc.cycles.max_bounces = 3
sc.cycles.use_denoising = bool(getattr(bpy.app.build_options, "openimagedenoise", False))
sc.render.use_persistent_data = True
sc.view_settings.view_transform = "Standard"


def material(rgb, rough=.35):
    m = bpy.data.materials.new("m")
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1)
    b.inputs["Roughness"].default_value = rough
    return m


w = bpy.data.worlds.new("w")
sc.world = w
w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (*spec["bg"], 1)
w.node_tree.nodes["Background"].inputs[1].default_value = .8

bpy.ops.mesh.primitive_plane_add(size=200)
bpy.context.object.data.materials.append(material(spec["bg"], .6))

ops = bpy.ops.mesh
MAKE = {"cube": lambda: ops.primitive_cube_add(size=1.6), "sphere": lambda: ops.primitive_uv_sphere_add(segments=48, ring_count=24),
        "cylinder": lambda: ops.primitive_cylinder_add(vertices=64), "cone": lambda: ops.primitive_cone_add(vertices=64),
        "torus": lambda: ops.primitive_torus_add(major_segments=64), "monkey": lambda: ops.primitive_monkey_add()}
top, reach = 1.0, 1.0
if spec.get("model"):  # một mô hình 3D đứng xoay trên bục
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=spec["model"])
    new = [o for o in bpy.data.objects if o not in before]
    bpy.context.view_layer.update()
    pts = [o.matrix_world @ v.co for o in new if o.type == "MESH" for v in o.data.vertices]
    lo, hi = [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]
    k = 3.2 / max(hi[2] - lo[2], (hi[0] - lo[0]) * .8, (hi[1] - lo[1]) * .8, 1e-9)
    hold = bpy.data.objects.new("hold", None)
    sc.collection.objects.link(hold)
    mid = bpy.data.objects.new("mid", None)  # đặt tâm đáy của mô hình vào trục xoay
    sc.collection.objects.link(mid)
    mid.parent, mid.location = hold, (-(lo[0] + hi[0]) / 2 * k, -(lo[1] + hi[1]) / 2 * k, -lo[2] * k)
    mid.scale = (k, k, k)
    for o in new:
        if o.parent is None:
            o.parent = mid
    hold.location = (0, 0, .25)
    for f in range(1, N + 2):
        hold.rotation_euler = (0, 0, 2 * math.pi * (f - 1) / N)
        hold.keyframe_insert("rotation_euler", frame=f)
    ops.primitive_cylinder_add(vertices=96, radius=2.1, depth=.25, location=(0, 0, .125))
    bpy.context.object.data.materials.append(material([c + (1 - c) * .2 for c in spec["bg"]], .5))
    top, reach = 3.45, 2.1
for o in spec["objects"]:
    MAKE[o["shape"]]()
    ob = bpy.context.object
    if o["shape"] == "cube":
        mod = ob.modifiers.new("bevel", "BEVEL")
        mod.width, mod.segments = .08, 4
    else:
        bpy.ops.object.shade_smooth()
    ob.data.materials.append(material(RGB[o["color"]]))
    s = max(.1, abs(o["size"]))
    x, y, z = o["x"], o["y"], max(o["z"], s)
    top, reach = max(top, z + s), max(reach, math.hypot(x, y) + s)
    for f in range(1, N + 1):
        a = 2 * math.pi * (f - 1) / N
        k, rot, p = s, 0, (x, y, z)
        if o["motion"] == "spin":
            rot = a
        elif o["motion"] == "bounce":
            p = (x, y, z + abs(math.sin(a)) * s)
        elif o["motion"] == "orbit":
            r, a0 = math.hypot(x, y), math.atan2(y, x)
            p = (r * math.cos(a0 + a), r * math.sin(a0 + a), z)
        elif o["motion"] == "grow":
            k = s * (1 + .12 * math.sin(a))
        ob.location, ob.scale, ob.rotation_euler = p, (k, k, k), (0, 0, rot)
        for path in ("location", "scale", "rotation_euler"):
            ob.keyframe_insert(path, frame=f)

for loc, energy, size in (((5, -6, 8), 900, 4), ((-7, -3, 5), 350, 6)):
    bpy.ops.object.light_add(type="AREA", location=loc)
    li = bpy.context.object
    li.data.energy, li.data.size = energy, size
    c = li.constraints.new("TRACK_TO")
    c.target = bpy.data.objects.get("aim") or bpy.data.objects.new("aim", None)
    if "aim" not in sc.collection.objects:
        sc.collection.objects.link(c.target)
        c.target.location = (0, 0, top / 2)

cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
sc.collection.objects.link(cam)
sc.camera = cam
portrait = spec["height"] > spec["width"]
dist = max(reach * (4.6 if portrait else 2.7), top * 2.6) + (3.5 if spec.get("model") else 2)  # bục rộng hơn khối cơ bản
cam.location = (dist * .25, -dist, top * .5 + dist * .28)
c = cam.constraints.new("TRACK_TO")
c.target = bpy.data.objects["aim"]

sc.render.image_settings.file_format = "PNG"
sc.render.filepath = out
bpy.ops.render.render(animation=True)
