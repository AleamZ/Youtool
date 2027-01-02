"""Runs inside Blender: blender -b --factory-startup --disable-autoexec -P blender_models.py -- job.json
Takes a small picture of each 3D model of a game, or turns one into a GLB with its colours baked in. Source files are only read."""
import heapq
import json
import math
import re
import sys

import bpy
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree

job = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))


def load(path):
    ext = path.rsplit(".", 1)[-1].lower()
    if ext == "fbx":
        if "fbx_import" in dir(bpy.ops.wm):
            return bpy.ops.wm.fbx_import(filepath=path)
        return bpy.ops.import_scene.fbx(filepath=path)
    if ext == "obj":
        return bpy.ops.wm.obj_import(filepath=path)
    return bpy.ops.import_scene.gltf(filepath=path)


def paint(tex=None, color=None, layer=None, emit=False):
    """A plain material from a picture, a colour or the colours stored on the corners of the mesh."""
    m = bpy.data.materials.new("m")
    m.use_nodes = True
    t = m.node_tree
    b = next(n for n in t.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Roughness"].default_value = .55
    src = None
    if tex:
        src = t.nodes.new("ShaderNodeTexImage")
        src.image = tex if not isinstance(tex, str) else bpy.data.images.load(tex, check_existing=True)
        src.image.alpha_mode = "NONE"  # game hay để mặt nạ trong kênh alpha, không phải độ trong suốt
    elif layer:
        src = t.nodes.new("ShaderNodeVertexColor")
        src.layer_name = layer
    if src:
        t.links.new(src.outputs["Color"], b.inputs["Base Color"])
    else:
        b.inputs["Base Color"].default_value = (*(color or (.8, .8, .8))[:3], 1)
    if emit and src:
        e = t.nodes.new("ShaderNodeEmission")
        t.links.new(src.outputs["Color"], e.inputs["Color"])
        t.links.new(e.outputs["Emission"], next(n for n in t.nodes if n.type == "OUTPUT_MATERIAL").inputs["Surface"])
    return m


def own_image(m):
    """The colour picture a file brings along itself, when it can really be opened."""
    for want in ("Base Color", "Emission Color", "Emission"):  # mô hình không cần đèn để màu ở phần phát sáng, màu nền là đen
        for n in m.node_tree.nodes if m and m.node_tree else []:
            if n.type == "TEX_IMAGE" and n.image and n.image.size[0] > 1 and any(l.to_socket.name == want for o in n.outputs for l in o.links):
                return n.image


def own_color(m):
    return tuple(m.diffuse_color) if m else None


def meshes(spec):
    """Import a file and leave nothing but painted, unparented meshes."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    load(spec["file"])
    shapes = {b.custom_shape for a in bpy.context.scene.objects if a.type == "ARMATURE" for b in a.pose.bones}  # hình vẽ cho xương, không thuộc về mô hình
    obs = [o for o in bpy.context.scene.objects if o.type == "MESH" and len(o.data.polygons) and o not in shapes]
    low = [o for o in obs if not re.search(r"_LOD[1-9]$|collider|_col$", o.name, re.I)]
    obs = low or obs
    if not obs:
        raise ValueError("no mesh")
    bpy.ops.object.select_all(action="DESELECT")
    for o in obs:
        o.hide_set(False)
        o.hide_viewport = False
        o.data = o.data.copy()
        o.select_set(True)
    bpy.context.view_layer.objects.active = obs[0]
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    done = {}
    for o in obs:
        me = o.data
        layer = me.color_attributes[0].name if len(me.color_attributes) else None
        if not me.materials:
            me.materials.append(None)
        for i, m in enumerate(list(me.materials)):
            name = re.sub(r"\.\d{3}$", "", m.name) if m else ""
            key = (name, layer, bool(me.uv_layers))
            if key not in done:
                known = spec["mats"].get(name) or (next(iter(spec["mats"].values())) if len(spec["mats"]) == 1 else {})
                if spec.get("film") and m:
                    done[key] = m  # bản đẹp mang theo cả ảnh bề mặt, giữ nguyên
                elif spec["tex"] and me.uv_layers:
                    done[key] = paint(tex=spec["tex"])
                elif known.get("tex") and me.uv_layers:
                    done[key] = paint(tex=known["tex"])
                elif known.get("color") and not layer:
                    done[key] = paint(color=[c ** 2.2 for c in known["color"]])
                elif own_image(m):
                    done[key] = paint(tex=own_image(m))
                elif layer:
                    done[key] = paint(layer=layer)
                else:
                    done[key] = paint(color=own_color(m))
            me.materials[i] = done[key]
    return obs


def studio(sc, *suns):
    w = bpy.data.worlds.new("w")
    sc.world = w
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (.95, .95, .95, 1) if job.get("clean") else (.62, .66, .72, 1)
    for turn, power in zip((-.7, 1.1), suns):
        sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
        sun.data.energy = power
        sun.rotation_euler = (.85, 0, turn)
        sc.collection.objects.link(sun)
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 64 if job.get("clean") else 12
    sc.cycles.max_bounces = 2
    sc.cycles.use_denoising = False
    sc.render.resolution_x = sc.render.resolution_y = job["size"]
    sc.view_settings.view_transform = "Standard"
    sc.render.image_settings.file_format = "JPEG"
    sc.render.image_settings.quality = 97 if job.get("clean") else 88


def picture(spec):
    obs = meshes(spec)
    sc = bpy.context.scene
    bpy.context.view_layer.update()
    pts = [o.matrix_world @ Vector(c) for o in obs for c in o.bound_box]
    lo, hi = [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]
    mid, r = Vector([(a + b) / 2 for a, b in zip(lo, hi)]), max((Vector(hi) - Vector(lo)).length / 2, 1e-6)
    studio(sc, 2.6, 1.0)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type = "ORTHO"
    cam.data.clip_start, cam.data.clip_end = r * .01, r * 10
    shots = {spec["back"]: Vector((-.45, 1, .38)), spec["out"]: Vector((.45, -1, .38))}  # mỗi model quay mặt một kiểu nên chụp cả hai phía; ảnh chính xong sau cùng
    for path, away in shots.items():
        view(cam, mid, r, away.normalized(), pts)
        sc.render.filepath = path
        bpy.ops.render.render(write_still=True)


MASKS = (r"^(tua|tentacle)", r"^(toc|hair)", r"^(tay|arms?)$")  # lớp UV mà game dùng để ghi: tua, tóc, tay bên nào


def sides(spec):
    """Four straight-on pictures of a character, upright and filling the frame, for reading where its waist, neck and eyes are."""
    obs = meshes(spec)
    sc = bpy.context.scene
    bpy.context.view_layer.update()
    pts = [o.matrix_world @ v.co for o in obs for v in o.data.vertices]
    lo, hi = Vector([min(p[i] for p in pts) for i in range(3)]), Vector([max(p[i] for p in pts) for i in range(3)])
    mid, r = (lo + hi) / 2, (hi - lo).length / 2
    studio(sc, 1.5, .8)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type = "ORTHO"
    cam.data.clip_start, cam.data.clip_end = r * .01, r * 10
    cam.data.ortho_scale = max(hi[2] - lo[2], hi[0] - lo[0], hi[1] - lo[1])
    for i in range(4):  # máy quay đi quanh: 0 là phía -Y
        a = i * math.pi / 2
        away = Vector((math.sin(a), -math.cos(a), 0))
        cam.location = mid + away * r * 4
        cam.rotation_euler = (math.pi / 2, 0, a)
        sc.render.filepath = spec["out"] + f".{i}.jpg"
        bpy.ops.render.render(write_still=True)
    with open(spec["out"], "w") as f:
        json.dump({"size": [hi[0] - lo[0], hi[2] - lo[2], hi[1] - lo[1]]}, f)


def view(cam, mid, r, away, pts):
    cam.location = mid + away * r * 4
    cam.rotation_euler = (-away).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()
    inv = cam.matrix_world.inverted()
    see = [inv @ p for p in pts]
    x, y = [p.x for p in see], [p.y for p in see]
    cam.location += cam.matrix_world.to_3x3() @ Vector(((max(x) + min(x)) / 2, (max(y) + min(y)) / 2, 0))
    cam.data.ortho_scale = max(max(x) - min(x), max(y) - min(y)) * 1.06


def read_masks(me):
    """The moving parts a game marked in spare UV layers, one number per corner; zeros where it marked nothing."""
    out = []
    for want in MASKS:
        layer, a = next((u for u in me.uv_layers if re.match(want, u.name, re.I)), None), [0.0] * (2 * len(me.loops))
        if layer:
            layer.data.foreach_get("uv", a)
        out.append(a[::2])
    return out


def write_masks(me, masks):
    """Keep the picture layer first, then exactly one layer per mask, so the reader knows them by order."""
    names = [u.name for u in me.uv_layers]
    first = next((u.name for u in me.uv_layers if u.active_render), names[0] if names else None)
    for n in names:
        if n != first:
            me.uv_layers.remove(me.uv_layers[n])
    if not first:
        me.uv_layers.new(name="UVMap")
    for i, vals in enumerate(masks):
        layer, flat = me.uv_layers.new(name=f"yt{i}", do_init=False), [0.0] * (2 * len(vals))
        flat[::2] = vals
        layer.data.foreach_set("uv", flat)


def box(obs):
    """A function that says where a point sits inside all these meshes, from 0 to 1 each way."""
    pts = [o.matrix_world @ Vector(c) for o in obs for c in o.bound_box]
    lo, hi = [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]
    return lambda p: Vector([(p[i] - lo[i]) / max(1e-9, hi[i] - lo[i]) for i in range(3)])


def borrowed(spec):
    """The moving parts of the game's own model, as points in space, for a film version that has no marks of its own."""
    obs = meshes(spec)
    for o in obs:
        o.matrix_world = Matrix.Rotation(-math.radians(spec["turn"]), 4, "Z") @ o.matrix_world
    at, pts = box(obs), []
    for o in obs:
        masks, place = read_masks(o.data), {}
        for k, l in enumerate(o.data.loops):
            place[l.vertex_index] = [m[k] for m in masks]
        pts += [(at(o.matrix_world @ o.data.vertices[i].co), v) for i, v in place.items()]
    if not any(any(v) for _, v in pts):
        return None
    tree = KDTree(len(pts))
    for i, (p, _) in enumerate(pts):
        tree.insert(p, i)
    tree.balance()
    return tree, [v for _, v in pts]


def whole(me, side):
    """Arms in one piece: a point goes with its neighbours, so no lone triangle of a fin or of hair is dragged along by a hand."""
    same, join = {}, {}
    key = [same.setdefault(tuple(round(c, 5) for c in v.co), len(same)) for v in me.vertices]  # đường nối ảnh tách đôi điểm, gộp lại
    val = [0.0] * len(same)
    for k, s in zip(key, side):
        val[k] = s
    for e in me.edges:
        a, b = key[e.vertices[0]], key[e.vertices[1]]
        if a != b:
            join.setdefault(a, set()).add(b)
            join.setdefault(b, set()).add(a)
    for _ in range(6):
        val = [v if not (n := join.get(i)) else max((-1.0, 0.0, 1.0), key=lambda s: sum(val[j] == s for j in n) + .5 * (v == s)) for i, v in enumerate(val)]
    seen, full = set(), {s: val.count(s) for s in (-1.0, 1.0)}
    for i, s in enumerate(val):
        if not s or i in seen:
            continue
        part, todo = {i}, [i]
        while todo:
            for j in join.get(todo.pop(), ()):
                if j not in part and val[j] == s:
                    part.add(j)
                    todo.append(j)
        seen |= part
        if len(part) < full[s] * .04:  # mảnh vụn lạc ngoài cánh tay
            for j in part:
                val[j] = 0.0
    return [val[k] for k in key]


def mend(obs, masks):
    """Complete an arm the game marked only in part (a hand without its sleeve, say) after the other arm, seen in a mirror. Says what it did: "" nothing, "mended" or "weak"."""
    pts, out, arm, size, join, tris, corner = [], [], [], [], [], [], []  # mọi điểm của mọi lưới, điểm trùng chỗ gộp làm một
    for o in obs:
        me, same, mw = o.data, {}, o.matrix_world
        turn, big = mw.to_3x3().inverted_safe().transposed(), mw.median_scale ** 2 / 3
        key = []
        for v in me.vertices:
            k = same.setdefault(tuple(round(c, 5) for c in v.co), len(pts))
            if k == len(pts):
                pts.append(mw @ v.co)
                out.append(Vector())
                arm.append(0.0)
                size.append(0.0)
                join.append([])
            out[k] += turn @ v.normal
            key.append(k)
        ks = [key[l.vertex_index] for l in me.loops]
        for k, a in zip(ks, masks[o.name][2]):
            if abs(a) >= .5:
                arm[k] = math.copysign(1.0, a)
        for e in me.edges:
            a, b = key[e.vertices[0]], key[e.vertices[1]]
            if a != b:
                join[a].append(b)
                join[b].append(a)
        me.calc_loop_triangles()
        for t in me.loop_triangles:
            tris.append([key[i] for i in t.vertices])
            for k in tris[-1]:
                size[k] += t.area * big
        corner.append((o.name, ks))
    full = {s: sum(z for a, z in zip(arm, size) if a == s) for s in (-1.0, 1.0)}
    if not all(full.values()):
        return ""
    tree = KDTree(len(pts))
    for i, p in enumerate(pts):
        tree.insert(p, i)
    tree.balance()
    xs, zs = [p.x for p in pts], [p.z for p in pts]
    tall, mid = max(zs) - min(zs), (max(xs) + min(xs)) / 2
    free = [p for p, a in zip(pts, arm) if not a]
    free = free[::max(1, len(free) // 400)]
    flip = lambda p, c: Vector((2 * c - p.x, p.y, p.z))
    # mặt soi gương: chỗ mà thân bên này trùng thân bên kia nhất; đồ đeo một bên không kéo lệch được vì mỗi điểm chỉ tính tới 5% chiều cao
    mid = min((mid + k * .005 * tall for k in range(-30, 31)), key=lambda c: sum(min(.05 * tall, tree.find(flip(p, c))[2]) for p in free))

    def twin(i, far):
        """What the other side has in the same place, facing the same way: 1 arm, 0 body, None nothing there."""
        _, j, d = tree.find(flip(pts[i], mid))
        if d > far * tall or Vector((-out[i].x, out[i].y, out[i].z)).dot(out[j]) <= 0:
            return None
        return abs(arm[j]) if (pts[j].x - mid) * (pts[i].x - mid) < 0 else None

    def lacks(s):
        """Points that are bare here and arm over there."""
        side = 1 if sum((p.x - mid) * z for p, a, z in zip(pts, arm, size) if a == s) > 0 else -1
        return {i for i, a in enumerate(arm) if not a and (pts[i].x - mid) * side > 0 and twin(i, .06)}

    def grow(seeds, over):
        seen, todo = set(), list(seeds)
        while todo:
            for j in join[todo.pop()]:
                if j in over and j not in seen:
                    seen.add(j)
                    todo.append(j)
        return seen

    gap = {}
    for s in full:
        want = lacks(s)
        got = grow([i for i, a in enumerate(arm) if a == s], want)
        gap[s] = sum(size[i] for i in got) / full[-s], got, want
    cut = {s: 0.0 for s in full}  # đường cắt giữa tay và thân dài bao nhiêu: tay đủ thì cắt gọn một vòng ở vai, tay thiếu thì nham nhở
    for t in tris:
        for s in full:
            i = [k for k in t if arm[k] == s]
            if 0 < len(i) < 3:
                a = i[0] if len(i) == 1 else next(k for k in t if arm[k] != s)
                b, c = [k for k in t if k != a][:2] if len(set(t)) == 3 else (a, a)
                cut[s] += (pts[b] - pts[c]).length / 2
    s = max(gap, key=lambda s: gap[s][0])
    if gap[s][0] < .12 or gap[s][0] < 2 * gap[-s][0] or cut[s] < 1.4 * cut[-s]:  # hai tay được đánh dấu như nhau: không đụng vào
        return ""
    got, want = gap[s][1:]
    lost = {i for i, a in enumerate(arm) if a == s and twin(i, .03) == 0}  # dấu lem sang thân
    new = {i for i, a in enumerate(arm) if a == s} - lost | got
    edge, rest = {j for i in new for j in join[i]} - new, {i for i in range(len(pts)) if i not in new}
    for i in edge:  # lỗ nhỏ nằm lọt trong tay, như cái cúc
        if i in rest:
            hole = grow([i], rest) | {i}
            rest -= hole
            if len(hole) < .05 * len(new):
                new |= hole
    main, left = set(), set(new)
    while left:  # chỉ giữ mảnh lớn nhất, mảnh vụn rơi lại trên thân thì bỏ
        i = left.pop()
        part = grow([i], left) | {i}
        left -= part
        main = max(main, part, key=len)
    ok = sum(size[i] for i in got) > .7 * sum(size[i] for i in want) and sum(size[i] for i in main) < 1.5 * max(full.values())
    for name, ks in corner:
        m = masks[name][2]
        if ok:
            masks[name][2] = [s if k in main else 0.0 if arm[k] == s else a for k, a in zip(ks, m)]
        else:  # không chắc thì giữ nguyên dấu, chỉ cho tay đó cử động nhẹ
            masks[name][2] = [a * .3 if a * s > 0 else a for a in m]
    return "mended" if ok else "weak"


def ease(obs, masks):
    """Let an arm take hold gradually where its skin runs on into the body, so raising it stretches the sleeve instead of tearing it."""
    pts = [(o.matrix_world @ Vector(c)).z for o in obs for c in o.bound_box]
    soft = .05 * (max(pts) - min(pts))
    for o in obs:
        me, arm = o.data, masks[o.name][2]
        if not any(arm):
            continue
        same, join, at = {}, {}, [o.matrix_world @ v.co for v in me.vertices]
        key = [same.setdefault(tuple(round(c, 5) for c in v.co), i) for i, v in enumerate(me.vertices)]
        val = {}
        for l, a in zip(me.loops, arm):
            k = key[l.vertex_index]
            val[k] = a if abs(a) < abs(val.get(k, 9)) else val[k]
        for e in me.edges:
            a, b = (key[i] for i in e.vertices)
            if a != b:
                join.setdefault(a, []).append(b)
                join.setdefault(b, []).append(a)
        far = {k: 0.0 for k, v in val.items() if abs(v) < .02}
        heap = [(0.0, k) for k in far]
        while heap:
            d, k = heapq.heappop(heap)
            if d > far[k]:
                continue
            for j in join.get(k, ()):
                n = d + (at[j] - at[k]).length
                if n < min(soft, far.get(j, 9e9)):
                    far[j] = n
                    heapq.heappush(heap, (n, j))
        hold = lambda k: (lambda t: max(.03, t * t * (3 - 2 * t)))(far.get(k, soft) / soft)
        masks[o.name][2] = [a * hold(key[l.vertex_index]) if abs(a) >= .02 else a for l, a in zip(me.loops, arm)]


def lend(obs, marks):
    at, out = box(obs), {}
    for o in obs:
        near = []
        for v in o.data.vertices:  # trung bình vài điểm gần nhất để mép tóc, mép tay không bị răng cưa
            got = marks[0].find_n(at(o.matrix_world @ v.co), 4)
            w = [1 / (d + 1e-4) for _, _, d in got]
            near.append([sum(marks[1][i][k] * a for (_, i, _), a in zip(got, w)) / sum(w) for k in range(3)])
            near[-1][2] = float(round(near[-1][2])) if got[0][2] < .1 else 0.0  # xa quá thì không phải tay
        for n, s in zip(near, whole(o.data, [n[2] for n in near])):
            n[2] = s
        out[o.name] = [[near[l.vertex_index][k] for l in o.data.loops] for k in range(3)]
    return out


def convert(spec):
    marks = borrowed(spec["like"]) if spec.get("like") and spec.get("rig") else None
    obs = meshes(spec)
    for o in obs if spec.get("turn") else []:  # đưa mặt trước của model về phía -Y; turn là góc của phía có mặt trước
        o.matrix_world = Matrix.Rotation(-math.radians(spec["turn"]), 4, "Z") @ o.matrix_world
    bpy.context.view_layer.update()
    masks = {} if not spec.get("rig") else lend(obs, marks) if marks else {o.name: read_masks(o.data) for o in obs}
    if masks:
        mend(obs, masks)
        ease(obs, masks)
    for o in obs:
        me = o.data
        tint = [m for m in me.materials if any(n.type == "VERTEX_COLOR" for n in m.node_tree.nodes)]
        if not tint:
            continue
        bpy.ops.object.select_all(action="DESELECT")  # màu theo đỉnh: in thành ảnh, vì nơi dựng video chỉ đọc ảnh
        o.select_set(True)
        bpy.context.view_layer.objects.active = o
        while me.uv_layers:
            me.uv_layers.remove(me.uv_layers[0])
        me.uv_layers.new(name="UVMap")
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=.004)
        bpy.ops.object.mode_set(mode="OBJECT")
        im = bpy.data.images.new("bake", 1024, 1024)
        layer = me.color_attributes[0].name
        mat = paint(layer=layer, emit=True)
        node = mat.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = im
        mat.node_tree.nodes.active = node
        me.materials.clear()
        me.materials.append(mat)
        sc = bpy.context.scene
        sc.render.engine = "CYCLES"
        sc.cycles.samples = 1
        sc.cycles.use_denoising = False
        bpy.ops.object.bake(type="EMIT", margin=6)
        im.pack()
        me.materials[0] = paint(tex=im)
    for o in obs if masks else []:
        write_masks(o.data, masks[o.name])
    bpy.ops.object.select_all(action="DESELECT")
    faces = sum(len(o.data.polygons) for o in obs)
    for o in obs:
        o.select_set(True)
        for m in o.data.materials:
            for n in m.node_tree.nodes:
                most = 4096 if spec.get("film") and n.type == "TEX_IMAGE" and any(l.to_socket.name == "Base Color" for o2 in n.outputs for l in o2.links) else 2048
                if n.type == "TEX_IMAGE" and n.image and max(n.image.size) > most:
                    n.image = n.image.copy()
                    k = most / max(n.image.size)
                    n.image.scale(max(1, int(n.image.size[0] * k)), max(1, int(n.image.size[1] * k)))
                    n.image.pack()
        if faces > 200000:
            d = o.modifiers.new("d", "DECIMATE")
            d.ratio = 200000 / faces
    bpy.ops.export_scene.gltf(filepath=spec["out"], export_format="GLB", use_selection=True, export_apply=True, export_animations=False, export_yup=True)


for s in job["models"]:
    try:
        {"glb": convert, "sides": sides}.get(job.get("do"), picture)(s)
    except Exception as e:  # một file hỏng không làm dừng cả lượt
        with open(s["out"] + ".err", "w", encoding="utf-8") as f:
            f.write(f"{type(e).__name__}: {e}"[:300])
