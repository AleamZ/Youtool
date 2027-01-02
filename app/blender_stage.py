"""Runs inside Blender: blender -b --factory-startup --disable-autoexec -P blender_stage.py -- clips.json
Films scenes acted by a product's own 3D characters. Reads exactly what the Unity stage reads; every position comes from app/acting.py."""
import json
import math
import os
import random
import struct
import sys

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

C = {n: i for i, n in enumerate("x y z yaw pitch roll sp sy sr hp hy hr lid amp phase lux luy luz lfx lfy lfz lw rux ruy ruz rfx rfy rfz rw talk open shape smile sq hx hz tx".split())}  # như CHANNELS trong acting.py
JOINTS = 48
V3 = np.array


def flip(a):
    """From YouTool's axes (y up, z away from the camera) to Blender's (z up)."""
    return a[..., [0, 2, 1]]


# ---- toán ---------------------------------------------------------------------------
def turn(x, y, z):
    """Rotation matrix for angles in degrees: z first, then x, then y."""
    (a, b, c), (d, e, f) = [[fn(math.radians(v)) for v in (x, y, z)] for fn in (math.cos, math.sin)]
    rx, ry, rz = V3([[1, 0, 0], [0, a, -d], [0, d, a]]), V3([[b, 0, e], [0, 1, 0], [-e, 0, b]]), V3([[c, -f, 0], [f, c, 0], [0, 0, 1]])
    return ry @ rx @ rz


def step(a, b, x):
    x = np.clip((x - a) / (b - a), 0, 1)
    return x * x * (3 - 2 * x)


def mix(a, b, w):
    return a + (b - a) * (w[:, None] if isinstance(w, np.ndarray) else w)


def quat(m):
    return Matrix(m.tolist()).to_quaternion()


def mat(q):
    return V3(q.to_matrix())


def towards(a, b, most):
    angle = math.degrees(a.rotation_difference(b).angle)
    angle = min(angle, 360 - angle)
    return a.slerp(b, min(1, most / angle)) if angle > 1e-4 else b


PADS = []  # chỗ đặt món lớn: x, z, bán kính, độ cao. Nền ở đó phẳng để nhà không bị cát lấp


def height(x, z):
    """Flat where the actors are and under large pieces, rolling further away."""
    h = hills(x, z)
    for a, b, r, level in PADS:
        d = np.hypot(np.asarray(x, float) - a, np.asarray(z, float) - b)
        h = h + (level - h) * step(r * 1.9, r, d)
    return h


def hills(x, z):
    x, z = np.asarray(x, float), np.asarray(z, float)
    away = np.clip((np.hypot(x, z) - 7) / 14, 0, 1) * np.clip((z + 6) / 8, 0, 1)
    return away * (np.sin(x * .21 + 1.3) * np.cos(z * .17 + .4) + .5 * np.sin(x * .43 + z * .31) + .25) * .55


# ---- nhân vật không xương: bẻ lưới theo số ---------------------------------------------
class Puppet:
    """The same bending as YouToolPuppet.cs. Lengths are in body heights, feet at y = 0, face towards +z."""

    def __init__(s, rest, tua, hair, arm, a):
        s.rest, s.body = rest, a["body"]
        s.waist, s.neck, s.nx, s.head = a["waist"], a["neck"], a["neckX"], max(.05, a["head"])
        s.mouth = a["mouth"] if len(a.get("mouth") or []) == 3 else None
        live = lambda m: m if len(m) == len(rest) and np.abs(m).max() > .02 else None
        s.tua, s.hair, s.arm = live(tua), live(hair), live(arm)
        x, y, z = rest.T
        near = (np.abs(y - s.waist) < .04) & (np.abs(x - s.nx) < .2)
        s.axis = rest[near].mean(0) if near.any() else V3([0, s.waist, 0.])
        s.axis[1] = s.waist
        s.t0, s.t1 = z.max(), z.min()
        s.which = np.full(len(rest), -1)
        if s.arm is not None:
            right = float((s.arm * (x - s.nx)).sum())
            s.which = np.where(np.abs(s.arm) < .02, -1, np.where((s.arm > 0) == (right >= 0), 1, 0))
        l, r, nl, nr = s.reach(0), s.reach(1), int((s.which == 0).sum()), int((s.which == 1).sum())
        both = nl >= 30 and nr >= 30
        hl = both and (l > r * 1.25 or nl > nr * 1.5)
        hr = both and not hl and (r > l * 1.25 or nr > nl * 1.5)
        s.arms = [s.find(0, min(min(l, r) if hl else l, .34), hl), s.find(1, min(min(l, r) if hr else r, .34), hr)]
        # phần không đổi theo khung
        s.below = np.clip((s.waist - y) / s.waist, 0, 1) if s.waist > .01 else np.zeros(len(rest))
        side = np.hypot(x - s.nx, z - s.axis[2])
        s.wh = step(s.neck - .05, s.neck + .05, y) * (1 - step(s.head * 1.5, s.head * 2.6, side))
        s.ws = step(s.waist, s.neck, y)
        for i, a in enumerate(s.arms):
            if a["on"]:
                m = s.which == i
                s.ws[m] = step(s.waist, s.neck, a["s"][1])
                a["m"], r0 = np.nonzero(m)[0], rest[m]
                a["w"] = step(0, .3, np.linalg.norm(r0 - a["s"], axis=1) / a["len"]) * np.clip(np.abs(s.arm[m]), 0, 1)
                d = a["h"] - a["e"]
                a["bend"] = step(-.14, .14, (r0 - a["e"]) @ (d / np.linalg.norm(d)) / a["len"])

    def shoulder(s, side):
        p = s.rest[s.which == side]
        if not len(p):
            return np.zeros(3)
        d = np.linalg.norm(p - V3([s.nx, s.neck - .03, s.axis[2]]), axis=1)
        return p[d < d.min() + .04].mean(0)

    def reach(s, side):
        p = s.rest[s.which == side]
        return float(np.linalg.norm(p - s.shoulder(side), axis=1).max()) if len(p) else 0.0

    def find(s, side, far, busy):
        p, a = s.rest[s.which == side], {"on": False, "busy": busy}
        if len(p) < 30 or far <= .08:
            return a
        a["s"] = s.shoulder(side)
        d = np.linalg.norm(p - a["s"], axis=1) / far
        mean = lambda lo, hi: p[(d > lo) & (d < hi)].mean(0) if ((d > lo) & (d < hi)).any() else np.zeros(3)
        a["h"], a["e"], a["len"] = mean(.88, 1.02), mean(.42, .58), far
        a["on"] = np.linalg.norm(a["e"] - a["s"]) > .02 and np.linalg.norm(a["h"] - a["e"]) > .02
        return a

    def pose(s, i, f):
        a, o = s.arms[i], s.arms[1 - i]
        side, k, k2 = (-1, C["lux"], C["rux"]) if i == 0 else (1, C["rux"], C["lux"])
        if o["on"] and a["busy"] != o["busy"] and (f[k + 6] > 0) != (f[k2 + 6] > 0):
            k = -1 if a["busy"] else k2 if f[k + 6] <= 0 else k
        w, ph = 0 if k < 0 else f[k + 6] * (.25 if a["busy"] else 1), f[C["phase"]]
        sway = math.sin(ph) * side * f[C["amp"]] * .8 + 2 * side if s.body == "human" and f[C["pitch"]] < 12 else math.sin(ph * .6 + side) * 6
        idle = quat(turn(sway, 0, f[C["tx"]] * .22))
        up = fore = idle
        if w > .001:
            most, one = .5 if a["busy"] else 1, Quaternion()
            to = lambda d, j: Vector(d.tolist()).rotation_difference(Vector((f[k + j] * side, f[k + j + 1], f[k + j + 2])))
            u = towards(one, to(a["e"] - a["s"], 0), 62 * most)
            q = towards(u, to(a["h"] - a["e"], 3), 92 * most)
            up, fore = idle.slerp(u, min(1, w)), idle.slerp(q, min(1, w))
        up = mat(up)
        return up, mat(fore), a["s"] + up @ (a["e"] - a["s"])

    def frame(s, f):
        g = lambda n: f[C[n]]
        x, y, z = s.rest.T
        p, ax = s.rest.copy(), s.axis
        amp, ph, hx, hz, tx, jaw = g("amp"), g("phase"), g("hx"), g("hz"), g("tx"), g("open") * g("talk")
        spine, headq = turn(g("sp"), g("sy"), g("sr")), turn(g("hp"), g("hy"), g("hr"))
        swing, body, done = amp / 34, s.body, np.zeros(len(p), bool)
        if s.tua is not None or body == "jelly":
            m = np.zeros(len(p), bool) if s.tua is None else s.tua > .001
            m |= (body == "jelly") & (y < s.waist)
            t = np.clip(s.tua[m], 0, 1) if s.tua is not None else s.below[m]
            k, a = .05 * (.6 + swing) * t ** 1.35, np.arctan2(z[m] - ax[2], x[m] - ax[0])
            p[m] += np.stack([np.sin(ph - 2.6 * t + a) * k + tx * .0035 * t * t, abs(math.sin(ph * .5)) * k * .5, np.cos(ph * .8 - 2.2 * t + a * 2) * k + hz * .6 * t * t], 1)
            done = m
        if body == "mermaid":
            m = ~done & (s.below > 0)
            ts = np.arange(JOINTS + 1) / JOINTS
            jq = np.stack([turn(math.sin(ph - 2.2 * t) * amp * gr, 0, math.sin(ph * .5 - 1.6 * t) * amp * .4 * gr + tx * t ** .8) for t, gr in zip(ts, step(0, .55, ts))])
            jp = ax + np.concatenate([np.zeros((1, 3)), np.cumsum(jq[1:] @ V3([0, -s.waist / JOINTS, 0]), 0)])
            j = s.below[m] * JOINTS
            k = np.minimum(j.astype(int), JOINTS - 1)
            off = np.stack([x[m] - ax[0], 0 * x[m], z[m] - ax[2]], 1)
            at = lambda n: jp[n] + np.einsum("nij,nj->ni", jq[n], off)
            p[m] = mix(at(k), at(k + 1), j - k)
        elif body == "human":
            m, o = ~done & (s.below > 0), None
            o, side = p[m] - ax, np.clip(x[m] / .04, -1, 1) * .5 + .5
            legs = mix(o @ turn(-math.sin(ph) * amp, 0, 0).T, o @ turn(math.sin(ph) * amp, 0, 0).T, side)
            p[m] = ax + mix(o, legs, step(0, .45, s.below[m]))
        elif body in ("fish", "whale"):
            length = max(.01, s.t0 - s.t1)
            t = np.clip((s.t0 - .3 * length - z) / (.7 * length), 0, 1)
            p[:, 0 if body == "fish" else 1] += np.sin(ph - 1.8 * t) * t * t * .17 * length * (.5 + .5 * swing)
        elif body == "ray":
            t = np.clip((np.abs(x) - .08) / .5, 0, 1)
            p[:, 1] += np.sin(ph - 1.15 * t) * (.1 + .09 * swing) * t ** 1.5
        if s.mouth and jaw > .01:
            mx, my, mw = s.mouth
            under = my - y
            w = (1 - step(.2 * s.head, .75 * s.head, np.abs(x - mx))) * step(-.3 * mw, .8 * mw, under) * (1 - step(.3 * s.head, .7 * s.head, under)) * (z > ax[2]) * (s.which < 0)
            if s.hair is not None:
                w = w * (1 - np.clip(s.hair * 4, 0, 1))
            p[:, 1] -= mw * .55 * jaw * w
        for i, a in enumerate(s.arms):
            if a["on"]:
                up, fore, e1 = s.pose(i, f)
                q = p[a["m"]]
                p[a["m"]] = mix(q, mix(a["s"] + (q - a["s"]) @ up.T, e1 + (q - a["e"]) @ fore.T, a["bend"]), a["w"])
        if body not in ("fish", "whale", "ray", "other"):
            if s.hair is not None:
                h2 = s.hair * s.hair
                k, late = h2 * (.014 + .012 * swing), np.sin(ph * .7 - y * 6) * .2 + 1
                p += np.stack([np.sin(ph * .45 + y * 5) * k + hx * late * h2, -(hx * hx + hz * hz) * 1.5 * h2, np.sin(ph * .4 + y * 4 + 1) * k + hz * late * h2], 1)
            np_ = V3([s.nx, s.neck, ax[2]])
            p = mix(p, np_ + (p - np_) @ headq.T, s.wh)
            p = mix(p, ax + (p - ax) @ spine.T, s.ws)
        return p


# ---- vẽ bằng công thức: mỗi phép tính thành một nút vật liệu -----------------------------
class E:
    """A number in a material. Arithmetic on it builds the nodes, so formulas read like formulas."""
    tree = None

    def __init__(s, out):
        s.out = out

    @staticmethod
    def op(kind, *args, clamp=False):
        n = E.tree.nodes.new("ShaderNodeMath")
        n.operation, n.use_clamp = kind, clamp
        for i, a in enumerate(args):
            E.put(n.inputs[i], a)
        return E(n.outputs[0])

    @staticmethod
    def put(socket, a):
        if isinstance(a, E):
            E.tree.links.new(a.out, socket)
        else:
            socket.default_value = a

    def __add__(s, o): return E.op("ADD", s, o)
    def __sub__(s, o): return E.op("SUBTRACT", s, o)
    def __mul__(s, o): return E.op("MULTIPLY", s, o)
    def __truediv__(s, o): return E.op("DIVIDE", s, o)
    def __rsub__(s, o): return E.op("SUBTRACT", o, s)
    def __neg__(s): return E.op("MULTIPLY", s, -1.0)
    __radd__, __rmul__ = __add__, __mul__


sin = lambda a: E.op("SINE", a)
low = lambda a, b: E.op("MINIMUM", a, b)
high = lambda a, b: E.op("MAXIMUM", a, b)
size = lambda a: E.op("ABSOLUTE", a)
sat = lambda a: E.op("ADD", a, 0.0, clamp=True)
lerp = lambda a, b, t: a + (b - a) * t


def soft(a, b, x):
    t = sat((x - a) / (b - a))
    return t * t * (3.0 - t * 2.0)


def rgb(c):
    """A hex colour as the linear numbers Blender works in."""
    v = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in v) + (1,)


def blend(a, b, t):
    """Mix two colours; each is a socket or a plain colour."""
    n = E.tree.nodes.new("ShaderNodeMix")
    n.data_type, n.clamp_factor = "RGBA", True
    E.put(n.inputs[0], t)
    for s, c in zip([i for i in n.inputs if i.type == "RGBA"], (a, b)):
        E.tree.links.new(c, s) if hasattr(c, "links") else setattr(s, "default_value", c)
    return next(o for o in n.outputs if o.type == "RGBA")


def xyz(socket):
    n = E.tree.nodes.new("ShaderNodeSeparateXYZ")
    E.tree.links.new(socket, n.inputs[0])
    return [E(o) for o in n.outputs]


def node(kind, **k):
    n = E.tree.nodes.new("ShaderNode" + kind)
    for a, v in k.items():
        setattr(n, a, v)
    return n


def knob(name):
    """A number that changes from frame to frame."""
    n = node("Value", name=name, label=name)
    return E(n.outputs[0])


def web(x, z, t):
    a, b = x + sin(z * 1.3 + t * .7) * .55, z + sin(x * 1.3 + t * .7) * .55
    a, b = a + sin(b * 2.7 - t * 1.1) * .3, b + sin(a * 2.7 - t * 1.1) * .3
    s = sin(a * 1.7 + t) + sin(a * -.85 + b * 1.47 - t * .8) + sin(a * -.85 - b * 1.47 + t * .6)
    return E.op("POWER", sat(1.0 - size(s) * .6), 4.0)


def finish(m, shader, colour, look, sea=True):
    """Water light on top, then distance fades everything into the colour of the sky."""
    t = m.node_tree
    if look["caustic"] > 0 and sea:
        x, y, z = xyz(node("NewGeometry").outputs["Position"])
        nz = xyz(node("NewGeometry").outputs["Normal"])[2]
        sec = knob("sec")
        light = (web(x * 1.5 + z * .3, y * 1.5 + z * .3, sec) * .55 + web(x * 2.7 + 7.0, y * 2.7 + 7.0 - z * .2, sec * 1.3) * .45) * look["caustic"] * sat(nz * .7 + .3)
        glow, both = node("Emission"), node("AddShader")
        t.links.new(colour, glow.inputs["Color"]) if hasattr(colour, "links") else setattr(glow.inputs["Color"], "default_value", colour)
        E.put(glow.inputs["Strength"], light)
        t.links.new(shader, both.inputs[0])
        t.links.new(glow.outputs[0], both.inputs[1])
        shader = both.outputs[0]
    far, mixer, sky = E(node("CameraData").outputs["View Distance"]), node("MixShader"), node("Emission")
    sky.inputs["Color"].default_value = rgb(look["sky"])
    E.put(mixer.inputs[0], sat((far - look["fogFrom"]) / (look["fogTo"] - look["fogFrom"])))
    t.links.new(shader, mixer.inputs[1])
    t.links.new(sky.outputs[0], mixer.inputs[2])
    t.links.new(mixer.outputs[0], node("OutputMaterial").inputs["Surface"])


def material(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.node_tree.nodes.clear()
    E.tree = m.node_tree
    return m


def picture(data, name, raw=False):
    path = os.path.join(job["work"], f"{name}.{'png' if data[:4] == bytes([137]) + b'PNG' else 'jpg'}")
    with open(path, "wb") as f:
        f.write(data)
    im = bpy.data.images.load(path)
    im.pack()
    os.unlink(path)
    im.alpha_mode = "CHANNEL_PACKED" if raw else "NONE"
    if raw:
        im.colorspace_settings.name = "Non-Color"
    return im


def skin(part, look, a=None, tone=None, eye=None):
    """What a model is painted with. Actors also get eyelids and a talking mouth, drawn from the same numbers as in Unity."""
    m = material("toon")
    t = m.node_tree
    if part["tex"]:
        i = node("TexImage", image=part["tex"])
        colour = i.outputs["Color"]
    else:
        c = node("RGB")
        c.outputs[0].default_value = part["color"]
        colour = c.outputs[0]
    p = node("BsdfPrincipled")
    rough, bare = None, None
    if part["bump"]:
        i, n = node("TexImage", image=part["bump"]), node("NormalMap")
        t.links.new(i.outputs["Color"], n.inputs["Color"])
        t.links.new(n.outputs[0], p.inputs["Normal"])
        rough = E(i.outputs["Alpha"])
    if a and a.get("eyes"):
        rest = node("Attribute", attribute_name="rest")
        x, y, z = xyz(rest.outputs["Vector"])  # toạ độ gốc của YouTool: y là chiều cao, z là phía trước
        front = E.op("GREATER_THAN", z, eye)
        line = tuple(v * k for v, k in zip(tone, (.1, .04, .05))) + (1,)
        lid = knob("lid")
        shut, happy = size(lid), E.op("LESS_THAN", lid, 0.0)
        for k in (0, 4):
            ex, ey, rx, ry = a["eyes"][k:k + 4]
            dx, dy = (x - ex) / rx, (y - ey) / ry
            inside = (1.0 - soft(.95, 1.12, E.op("SQRT", dx * dx + dy * dy))) * front * E.op("GREATER_THAN", shut, .01)
            x2, lx, ly = low(dx * dx, 1.2), lerp(-.5, .2, happy), lerp(.35, -.6, happy)
            edge = lerp(1.15, lx, shut) + lerp(-.6, ly, shut) * x2
            under = lerp(-1.3, lx, soft(.55, 1.0, shut)) + lerp(.6, ly, shut) * x2
            colour = blend(colour, tone, inside * high(soft(-.06, .06, dy - edge), 1.0 - soft(-.06, .06, dy - under)))
            thick = .13 * (1.0 - x2 * .5)
            colour = blend(colour, line, inside * soft(.05, .25, shut) * (1.0 - soft(.5, 1.0, size(dy - edge) / thick)))
        if len(a.get("mouth") or []) == 3:
            mx, my, mw = a["mouth"]
            talk, open_, shape, smile, aa = knob("talk"), knob("open"), knob("shape"), knob("smile"), .035
            dx, dy, oh, wide = (x - mx) / mw, (y - my) / mw, sat(-shape), sat(shape)
            W = .92 * (1.0 - oh * .42) * (1.0 + wide * .18) * (1.0 - open_ * .12)
            u = dx / W
            x2 = sat(u * u)
            mid = dy - (lerp(.16, .5, sat(smile)) - .75 * sat(-smile)) * (x2 - .45) * (1.0 - oh * .5)
            H, arc = open_ * lerp(1.05, 1.25, oh), E.op("SQRT", 1.0 - x2)
            up, down = H * lerp(.2, .55, soft(0.0, .6, oh)) * arc, H * -.85 * arc
            on = talk * front * E.op("GREATER_THAN", talk, .001)
            sx, sy = dx / 1.05, (dy + H * .25) / (.75 + H * .5)
            bare = (1.0 - soft(1.15, 1.6, E.op("SQRT", sx * sx + sy * sy))) * on
            colour = blend(colour, tone, bare)
            across = 1.0 - soft(1.0 - aa, 1.0 + aa, size(u))
            hole = soft(-aa, aa, up - mid) * soft(-aa, aa, mid - down) * across * soft(.02, .1, H) * on
            inner = blend(rgb("#5c1721"), rgb("#8c2630"), sat((mid - down) / high(H, .01)))
            tx, ty = dx / (W * .62), (mid - down + H * .05) / high(H * .48, .01)
            inner = blend(inner, rgb("#ed757a"), 1.0 - soft(.85, 1.05, E.op("SQRT", tx * tx + ty * ty)))
            inner = blend(inner, rgb("#faf5f0"), soft(-aa, aa, mid - (up - H * .2)) * soft(.35, .6, H) * (1.0 - oh))
            colour = blend(colour, inner, hole)
            thick, near = .085 * (1.0 - x2 * .55), low(size(mid - up), size(mid - down))
            colour = blend(colour, tuple(v * k for v, k in zip(tone, (.25, .07, .08))) + (1,), (1.0 - soft(0.0, 1.0, (near - thick * .5) / .05)) * across * on)
    hsv = node("HueSaturation")
    hsv.inputs["Saturation"].default_value = 1.2
    t.links.new(colour, hsv.inputs["Color"])
    colour = hsv.outputs[0]
    t.links.new(colour, p.inputs["Base Color"])
    for k, v in (("Roughness", .55), ("Specular IOR Level", .35), ("Subsurface Weight", .12 if a else 0), ("Subsurface Scale", .05), ("Sheen Weight", .15 if a else 0)):
        if k in p.inputs:
            p.inputs[k].default_value = v
    if rough:
        E.put(p.inputs["Roughness"], sat(rough * .8 + .15))
    finish(m, p.outputs[0], colour, look)
    return m


# ---- đọc mô hình ----------------------------------------------------------------------
def load(path, rig):
    """The parts of an unpacked model (gen.unpack)."""
    with open(path, "rb") as f:
        d = f.read()
    at = 0

    def num(kind="i"):
        nonlocal at
        v, = struct.unpack_from("<" + kind, d, at)
        at += 4
        return v

    def many(kind):
        nonlocal at
        n = num()
        a = np.frombuffer(d, "<" + kind + "4", n, at)
        at += 4 * n
        return a

    def raw():
        nonlocal at
        n = num()
        at += n
        return d[at - n:at]
    parts = []
    for i in range(num()):
        v, n, uv, tri = many("f").reshape(-1, 3).astype(float), many("f").reshape(-1, 3), many("f").reshape(-1, 2), many("i").reshape(-1, 3)
        masks = [many("f") for _ in range(3)] if rig else []
        color = tuple(num("f") for _ in range(4))
        tex, bump = raw(), raw() if rig else b""
        name = f"{os.path.basename(path)}-{i}"
        parts.append({"v": v, "n": n, "uv": uv, "tri": tri, "masks": masks, "color": color, "tex": picture(tex, name) if tex else None, "bump": picture(bump, name + "-b", True) if bump else None})
    return parts


def build(name, v, tri, uv, m, normals=None):
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(v))
    me.vertices.foreach_set("co", flip(v).astype("f").ravel())
    loops = tri[:, [0, 2, 1]].ravel()  # đổi trục là soi gương nên phải đảo chiều tam giác
    me.loops.add(len(loops))
    me.loops.foreach_set("vertex_index", loops.astype("i"))
    me.polygons.add(len(tri))
    me.polygons.foreach_set("loop_start", np.arange(0, len(loops), 3, dtype="i"))
    me.polygons.foreach_set("loop_total", np.full(len(tri), 3, dtype="i"))
    me.polygons.foreach_set("use_smooth", np.ones(len(tri), bool))
    if uv is not None and len(uv):
        me.uv_layers.new(name="UVMap").data.foreach_set("uv", uv[:, [0, 1]][tri[:, [0, 2, 1]].ravel()].astype("f").ravel())
    me.update(calc_edges=True)
    me.validate()
    if normals is not None and len(normals) == len(v) and len(me.loops) == len(loops):
        me.normals_split_custom_set_from_vertices(flip(normals).tolist())
    me.materials.append(m)
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    return o


def tone_of(parts, tall, a, mid):
    """Skin colour, read from the cheeks just below the eyes."""
    found = []
    for q in parts:
        x, y, z = (q["v"] / tall).T
        pick = np.zeros(len(x), bool)
        for e in (0, 4):
            dx, dy = (x - a["eyes"][e]) / a["eyes"][e + 2], (y - a["eyes"][e + 1]) / a["eyes"][e + 3]
            pick |= (z > mid) & (np.abs(dx) < 1) & (dy < -1.25) & (dy > -2.2)
        if pick.any() and q["tex"] and len(q["uv"]) == len(x):
            w, h = q["tex"].size
            px = np.empty(w * h * 4, "f")
            q["tex"].pixels.foreach_get(px)
            u = q["uv"][pick] % 1
            found += px.reshape(h, w, 4)[np.minimum((u[:, 1] * h).astype(int), h - 1), np.minimum((u[:, 0] * w).astype(int), w - 1), :3].tolist()
    if not found:
        return rgb("#ffd1bd")
    c = sorted(found, key=lambda c: c[0] * .3 + c[1] * .59 + c[2] * .11)[len(found) * 3 // 4]
    return tuple(v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in c) + (1,)  # điểm ảnh 8 bit được trả về ở dạng sRGB


class Actor:
    def __init__(s, a, look):
        parts = load(a["mesh"], True)
        tall = max(q["v"][:, 1].max() for q in parts)
        s.a, s.f, s.obs = a, np.array(a["f"], float).reshape(-1, len(C)), []
        rest = np.concatenate([q["v"] for q in parts]) / tall
        tone, eye = rgb("#ffd1bd"), 0.0
        if a.get("eyes"):
            near = (np.abs(rest[:, 1] - a["eyes"][1]) < .05) & (np.abs(rest[:, 0] - a["neckX"]) < a["head"])
            if near.any():
                mid, front = rest[near, 2].mean(), rest[near, 2].max()
                tone, eye = tone_of(parts, tall, a, mid), float(mid + (front - mid) * .25)
        s.root = bpy.data.objects.new("actor", None)
        bpy.context.scene.collection.objects.link(s.root)
        # gộp các đỉnh trùng chỗ ở đường nối ảnh, để bóng đổ trên da liền mạch
        keep, s.cut, base = [], [], 0
        for q in parts:
            _, first, back = np.unique(np.round(q["v"] / tall, 5), axis=0, return_index=True, return_inverse=True)
            back = back.ravel()
            v, tri = q["v"][first] / tall, back[q["tri"]]
            whole = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])
            m = skin(q, look, a, tone, eye)
            o = build("actor", v, tri[whole], None, m)
            if len(q["uv"]):
                corner = q["tri"][whole][:, [0, 2, 1]].ravel()
                if len(o.data.loops) == len(corner):
                    o.data.uv_layers.new(name="UVMap").data.foreach_set("uv", q["uv"][corner].astype("f").ravel())
            o.data.attributes.new("rest", "FLOAT_VECTOR", "POINT").data.foreach_set("vector", v.astype("f").ravel())
            o.parent = s.root
            s.obs.append((o, m))
            keep.append((v, [x[first] if len(x) == len(q["v"]) else np.zeros(len(first)) for x in q["masks"]]))
            s.cut.append((base, base + len(v)))
            base += len(v)
        s.p = Puppet(np.concatenate([v for v, _ in keep]), *[np.concatenate([m[i] for _, m in keep]) for i in range(3)], a)

    def act(s, i):
        f = s.f[min(i, len(s.f) - 1)]
        g, v = lambda n: float(f[C[n]]), s.p.frame(f)
        for (o, m), (a, b) in zip(s.obs, s.cut):
            o.data.vertices.foreach_set("co", flip(v[a:b]).astype("f").ravel())
            o.data.update()
            for n in m.node_tree.nodes:
                if n.type == "VALUE" and n.name in C:
                    n.outputs[0].default_value = g(n.name)
        tall = 1 + g("sq")
        r = turn(0, g("yaw"), 0) @ turn(g("pitch"), 0, g("roll")) @ np.diag([tall ** -.5, tall, tall ** -.5]) * s.a["height"]
        r = r[[0, 2, 1]][:, [0, 2, 1]]  # cùng phép đổi trục ở cả hai phía
        s.root.matrix_world = Matrix.Translation((g("x"), g("z"), g("y") + float(height(g("x"), g("z"))))) @ Matrix(r.tolist()).to_4x4()


# ---- bối cảnh -------------------------------------------------------------------------
def ground(look):
    n, w = 180, 220
    side = (np.arange(n + 1) / n - .5) * w
    x, z = (a.ravel() for a in np.meshgrid(side, side))
    i = (np.arange(n)[:, None] * (n + 1) + np.arange(n)).ravel()
    tri = np.concatenate([np.stack([i, i + n + 1, i + 1], 1), np.stack([i + 1, i + n + 1, i + n + 2], 1)])
    m = material("ground")
    px, py, _ = xyz(node("NewGeometry").outputs["Position"])
    far = sat(1.0 - E(node("CameraData").outputs["View Distance"]) / 40.0)
    ripple = sin(py * 7.0 + sin(px * 1.1) * 1.6 + sin(px * .37 + py * .6) * 2.0) * .5 + .5
    patches = sin(px * .31 + sin(py * .23) * 2.0) * sin(py * .27 + 1.0) * .5 + .5
    grain = node("TexNoise")
    grain.inputs["Scale"].default_value = 60
    m.node_tree.links.new(node("NewGeometry").outputs["Position"], grain.inputs["Vector"])
    colour = blend(rgb(look["groundDark"]), rgb(look["ground"]), sat(.45 + patches * .35 + (ripple - .5) * far * .35 + (E(grain.outputs[0]) - .5) * far * .35))
    bump, p = node("Bump"), node("BsdfPrincipled")
    bump.inputs["Distance"].default_value = .05
    E.put(bump.inputs["Height"], ripple * .7 + E(grain.outputs[0]) * .3)
    E.put(bump.inputs["Strength"], far * .5)
    m.node_tree.links.new(bump.outputs[0], p.inputs["Normal"])
    m.node_tree.links.new(colour, p.inputs["Base Color"])
    p.inputs["Roughness"].default_value = .9
    finish(m, p.outputs[0], colour, look)
    return build("ground", np.stack([x, height(x, z), z], 1), tri, None, m), m


def air(c, look):
    """Sunbeams, bubbles and bright dust. Returns a function that moves them."""
    rnd, moving = random.Random(c["seed"] * 7 + 3), []
    r = rnd.uniform

    def glow(name, color, power, alpha=None, across=False, ring=False):
        m = material(name)
        t, e, clear, mx = m.node_tree, node("Emission"), node("BsdfTransparent"), node("MixShader")
        e.inputs["Color"].default_value, e.inputs["Strength"].default_value = color, power
        if across:  # mờ dần ra mép và xuống dưới
            u, v, _ = xyz(node("TexCoord").outputs["Generated"])
            E.put(mx.inputs[0], sin(u * math.pi) * sin(u * math.pi) * soft(0.0, .7, v) * alpha)
        elif ring:  # bong bóng trong suốt, chỉ thấy viền và một đốm sáng
            n, (nx, _, nz) = node("LayerWeight"), xyz(node("NewGeometry").outputs["Normal"])
            n.inputs["Blend"].default_value = .5
            E.put(mx.inputs[0], sat(soft(.45, .95, E(n.outputs["Facing"])) * alpha + .05 + soft(.8, .95, nz * .8 - nx * .6) * .7))
        else:
            E.put(mx.inputs[0], alpha)
        t.links.new(clear.outputs[0], mx.inputs[1])
        t.links.new(e.outputs[0], mx.inputs[2])
        t.links.new(mx.outputs[0], node("OutputMaterial").inputs["Surface"])
        for k, v in (("blend_method", "BLEND"), ("surface_render_method", "BLENDED"), ("shadow_method", "NONE")):
            try:
                setattr(m, k, v)
            except (AttributeError, TypeError):
                pass  # mỗi đời Blender một tên
        return m

    def put(o):
        o.visible_shadow = False
        return o
    quad, face = V3([[-.5, -.5, 0], [.5, -.5, 0], [-.5, .5, 0], [.5, .5, 0]], float), V3([[0, 2, 1], [1, 2, 3]])
    for i in range(12 if look["rays"] > 0 else 0):
        o = put(build("ray", quad, face, None, glow("ray", rgb(look["sun"]), 1, look["rays"] * (.22 + .12 * (i % 3)), True)))
        o.scale, o.rotation_euler = (r(.8, 2.6), 1, 24), (0, math.radians(14), 0)
        moving.append((o, r(-16, 16), 10, r(5, 24), 0))
    drop = bpy.data.meshes.new("drop")
    import bmesh
    b = bmesh.new()
    bmesh.ops.create_icosphere(b, subdivisions=3, radius=.5)
    for p in b.faces:
        p.smooth = True
    b.to_mesh(drop)
    b.free()
    for name, n, m, place, big in (("bubble", int(look["bubbles"] * 40), glow("bubble", (.8, .97, 1, 1), 1.1, .6, ring=True), lambda: (r(-9, 9), r(0, 9), r(1.5, 13), r(.35, 1)), (.04, .15)),
                                   ("dust", int(look["bubbles"] * 90) + 20, glow("dust", (1, 1, .95, 1), 1, .4), lambda: (r(-10, 10), r(0, 8), r(-3, 12), r(.03, .12)), (.01, .03))):
        me = drop.copy()
        me.materials.append(m)
        for _ in range(n):
            o = put(bpy.data.objects.new(name, me))
            bpy.context.scene.collection.objects.link(o)
            o.scale = (r(*big),) * 3
            moving.append((o, *place()))

    def move(sec):
        for o, x, y, z, up in moving:
            if not up:
                o.location = (x + math.sin(sec * .25 + z) * .5, z, y)
            else:
                o.location = (x + math.sin(sec * (.6 + up) + z * 3) * .18, z + math.cos(sec * .5 + x) * .1, (y + sec * up) % 9)
    return move


def stage(c):
    look, size = c["look"], (c["width"], c["height"])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    names = [e.identifier for e in type(sc.render).bl_rna.properties["engine"].enum_items] if job["engine"] != "CYCLES" else []
    sc.render.engine = "CYCLES" if job["engine"] == "CYCLES" else "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in names else "BLENDER_EEVEE"
    sc.render.resolution_x, sc.render.resolution_y = size
    sc.render.resolution_percentage = 100
    sc.render.fps = c["fps"]
    sc.render.use_persistent_data = True
    sc.render.image_settings.file_format = "JPEG"
    sc.render.image_settings.quality = 95
    sc.view_settings.view_transform = "Standard"
    if sc.render.engine == "CYCLES":
        sc.cycles.samples, sc.cycles.use_denoising, sc.cycles.max_bounces = job["samples"], False, 3
    for k, v in (("taa_render_samples", job["samples"]), ("use_gtao", True), ("gtao_distance", .5), ("use_raytracing", job["samples"] >= 32), ("use_shadows", True), ("use_soft_shadows", True), ("shadow_cascade_size", "4096"), ("use_shadow_high_bitdepth", True)):
        try:
            setattr(sc.eevee, k, v)
        except (AttributeError, TypeError):
            pass  # mỗi đời Blender có vài mục khác nhau
    w = sc.world = bpy.data.worlds.new("w")
    w.use_nodes = True
    E.tree = w.node_tree
    w.node_tree.nodes.clear()
    d = xyz(node("TexCoord").outputs["Generated"])[2]
    seen, light, mx = node("Background"), node("Background"), node("MixShader")  # cái nhìn thấy là trời, cái chiếu sáng là màu nền của cảnh
    w.node_tree.links.new(blend(rgb(look["sky"]), rgb(look["top"]), soft(0.0, .6, d)), seen.inputs["Color"])
    w.node_tree.links.new(blend(rgb(look["ambientLow"]), blend(rgb(look["ambientTop"]), rgb(look["ambientLow"]), .7), d * .5 + .5), light.inputs["Color"])
    light.inputs["Strength"].default_value = .62
    w.node_tree.links.new(node("LightPath").outputs["Is Camera Ray"], mx.inputs[0])
    w.node_tree.links.new(light.outputs[0], mx.inputs[1])
    w.node_tree.links.new(seen.outputs[0], mx.inputs[2])
    w.node_tree.links.new(mx.outputs[0], node("OutputWorld").inputs["Surface"])

    def sun(power, color, yaw, pitch, soft_=.05, shadow=True):
        s = bpy.data.lights.new("sun", "SUN")
        s.energy, s.color, s.angle, s.use_shadow = power, color[:3], soft_, shadow
        o = bpy.data.objects.new("sun", s)
        a = flip(turn(pitch, yaw, 0) @ V3([0, 0, 1.]))
        o.rotation_euler = Vector(a.tolist()).to_track_quat("-Z", "Y").to_euler()
        sc.collection.objects.link(o)
    sun(look["sunPower"] * 2.3, rgb(look["sun"]), look["sunYaw"], look["sunPitch"])
    sun(look["sunPower"] * .9, rgb(look["top"]), 205, 25, .3, False)  # viền sáng sau lưng, tách nhân vật khỏi nền
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.clip_start, cam.data.clip_end, cam.data.sensor_fit = .1, 400, "VERTICAL"
    PADS[:] = []
    for x in sorted(c.get("props") or [], key=lambda x: -x["size"]):
        if x["size"] >= 2.5:
            PADS.append((x["x"], x["z"], x["size"] * .6, float(height(x["x"], x["z"]))))
    _, sand = ground(look)
    cache, mats = {}, [sand]
    for x in c.get("props") or []:
        if x["mesh"] not in cache:
            cache[x["mesh"]] = []
            for q in load(x["mesh"], True):
                m = skin(q, look)
                mats.append(m)
                cache[x["mesh"]].append(build("prop", q["v"], q["tri"], q["uv"], m, q["n"]))
                bpy.context.scene.collection.objects.unlink(cache[x["mesh"]][-1])
        obs = cache[x["mesh"]]
        pts = [Vector(v) for o in obs for v in o.bound_box]
        big = max(max(0, max(p[i] for p in pts)) - min(0, min(p[i] for p in pts)) for i in range(3)) or 1
        for o in obs:
            o = bpy.data.objects.new("prop", o.data)
            sc.collection.objects.link(o)
            o.scale = (x["size"] / big,) * 3
            o.location = (x["x"], x["z"], float(height(x["x"], x["z"])) + x["y"] - .02 * x["size"])
            o.rotation_euler = (0, 0, -math.radians(x["yaw"]))
    cast = [Actor(a, look) for a in c.get("actors") or []]
    mats += [m for a in cast for _, m in a.obs]
    clocks = [n.outputs[0] for m in mats for n in m.node_tree.nodes if n.type == "VALUE" and n.name.startswith("sec")]
    move = air(c, look)
    os.makedirs(c["folder"], exist_ok=True)
    for f in range(c["frames"]):
        out = os.path.join(c["folder"], f"f_{f + 1:04}.jpg")
        if os.path.exists(out):  # bị ngắt giữa chừng thì quay tiếp
            continue
        sec, k = f / c["fps"], c["camera"][f * 7:f * 7 + 7]
        for o in clocks:
            o.default_value = sec * .9
        eye, aim = Vector((k[0], k[2], max(k[1], float(height(k[0], k[2])) + .3))), Vector((k[3], k[5], k[4]))
        cam.location, cam.rotation_euler, cam.data.angle = eye, (aim - eye).to_track_quat("-Z", "Y").to_euler(), math.radians(k[6])
        for a in cast:
            a.act(f)
        move(sec)
        sc.render.filepath = out + ".part.jpg"
        bpy.ops.render.render(write_still=True)
        os.replace(out + ".part.jpg", out)


if __name__ == "__main__":
    job = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
    for clip in job["clips"]:
        stage(clip)
    print("YOUTOOL-XONG")
