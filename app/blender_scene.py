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
dist = max(reach * (4.6 if portrait else 2.7), top * 2.6) + 2
cam.location = (dist * .25, -dist, top * .5 + dist * .28)
c = cam.constraints.new("TRACK_TO")
c.target = bpy.data.objects["aim"]

sc.render.image_settings.file_format = "PNG"
sc.render.filepath = out
bpy.ops.render.render(animation=True)
