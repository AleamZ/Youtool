"""The whole video as a comic, drawn from the script before anything is voiced or filmed, so the owner sees the story first.
Scenes acted by 3D characters are photographed in Unity, one still each; the others show what their card or picture will look like."""
import hashlib
import json
import math
import re
import shutil
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from . import acting, activity, config, db, media, unity

LOOK = 6  # tăng số này khi đổi cách vẽ, để khung cũ được vẽ lại
BATCH = 30  # số khung mỗi lần mở Unity: đủ nhiều cho nhanh, đủ ít để thấy dần và dừng được
SIZE = {"short": (720, 1280), "long": (1280, 720)}


def folder(vid) -> Path:
    return db.DATA / "comics" / str(vid)


def names(script: dict, fmt: str, lang: str) -> list[str]:
    """One file name per scene. The same scene keeps its name, so only changed ones are drawn again."""
    return [hashlib.sha256(json.dumps([LOOK, fmt, lang, sc], sort_keys=True).encode()).hexdigest()[:24] for sc in script["scenes"]]


def panels(vid, script, fmt, lang) -> list[str]:
    d = folder(vid)
    return [n if (d / f"{n}.jpg").exists() else "" for n in names(script, fmt, lang)]


def file(vid, name) -> Path:
    if not re.fullmatch(r"[0-9a-f]{24}", name):
        raise ValueError("Không có khung này")
    return folder(vid) / f"{name}.jpg"


def seconds(text: str) -> float:
    return max(1.8, len(text) / 15)


def draw(vid, script, fmt, lang, pid, seed=0):
    size, d = SIZE["short" if fmt == "short" else "long"], folder(vid)
    d.mkdir(parents=True, exist_ok=True)
    todo = {n: i for i, n in enumerate(names(script, fmt, lang)) if not (d / f"{n}.jpg").exists()}
    plain = [(n, i) for n, i in todo.items() if script["scenes"][i]["visual"] != "act"]
    if plain:
        real, pal = media.pick_assets({"scenes": [script["scenes"][i] for _, i in plain]}, pid)["scenes"], media.PALETTES[seed % len(media.PALETTES)]
        for (n, i), sc in zip(plain, real):
            activity.say(f"Vẽ khung {i + 1}/{len(script['scenes'])}")
            _save(_card(sc, size, lang, pal, d), d / f"{n}.jpg")
    acts = [(n, i) for n, i in todo.items() if script["scenes"][i]["visual"] == "act"]
    for at in range(0, len(acts), BATCH):
        part = acts[at:at + BATCH]
        activity.say(f"Vẽ khung {at + 1}-{at + len(part)}/{len(acts)}" if len(acts) > 1 else "Vẽ khung")
        scenes = [script["scenes"][i] for _, i in part]
        specs = media.act_shots({"scenes": scenes}, [(seconds(s["narration"]), []) for s in scenes], size, pid, d / "khong", lang)
        shots = {n: _still(specs[k], scenes[k]["act"]) for k, (n, _) in enumerate(part)}
        try:
            media.unity_stills({d / f"{n}.part.jpg": s for n, s in shots.items()})
        finally:  # khung đã chụp được thì giữ lại dù khung sau hỏng
            for (n, _), sc in zip(part, scenes):
                raw = d / f"{n}.part.jpg"
                if raw.exists():
                    with Image.open(raw) as im:
                        _save(_talk(ink(im.convert("RGB")), sc, shots[n], lang), d / f"{n}.jpg")
                    raw.unlink()


def tidy(vid, script, fmt, lang):
    keep = {f"{n}.jpg" for n in names(script, fmt, lang)}
    for f in folder(vid).glob("*.jpg"):
        if f.name not in keep:
            f.unlink(missing_ok=True)


def forget(vid):
    shutil.rmtree(folder(vid), ignore_errors=True)


def _save(im, out: Path):
    tmp = out.with_suffix(".tmp")
    im.convert("RGB").save(tmp, format="JPEG", quality=86)
    tmp.replace(out)


def _heads(row, actors, tall) -> list[tuple | None]:
    """Where each face is in the picture (left, top, right, bottom from 0 to 1) how much of it can be seen, and the whole body."""
    found = []
    for a in actors:
        f, h = dict(zip(acting.CHANNELS, a["f"])), a["height"]
        eyes, mouth = a.get("eyes") or [], a.get("mouth") or []
        low = min([a["neck"]] + [m - .07 for m in mouth[1:2]])  # cằm có khi thấp hơn chỗ đo được là cổ
        lean = sum(abs(math.sin(math.radians(f[k]))) for k in ("sr", "roll")) * max(0, a["neck"] - a["waist"])
        if not mouth and a.get("body", "human") not in ("mermaid", "jelly", "human"):  # cua, cá: mặt nằm trên thân, không có cổ
            low = min(low, .3)
        half = max(a["head"], .12, *(abs(e - a["neckX"]) + .05 for e in eyes[::4])) * 1.1 + min(.15, lean * .7)
        p = (f["x"] - a["neckX"] * h * .7, f["y"], f["z"])
        far = sum((p[k] - row[k]) * (row[3 + k] - row[k]) for k in range(3))
        to = lambda b: b and ((b[0] + 1) / 2, (1 - b[3]) / 2, (b[1] + 1) / 2, (1 - b[2]) / 2)
        found.append((far, to(acting._seen(row, p, half * h, low * h, h, tall)), to(acting._seen(row, p, max(.16, a["head"], a.get("wide", 0) * .8) * h, 0, h, tall))))
    both = lambda a, b: max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1])) / max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))
    return [box and (box, max(0.0, both(box, (0, 0, 1, 1)) - sum(both(box, body) for near, _, body in found if body and near < far - .05)), body) for far, box, body in found]


def _still(spec: dict, act: dict) -> dict:
    """The one frame that tells the scene best: whoever speaks is in view, the others too, in the middle of a gesture."""
    n, total, tall = len(acting.CHANNELS), spec["frames"], spec["height"] > spec["width"]
    weigh = [4 if c["name"] == act["speaker"] else 2 if c["name"] == act["focus"] else 1 for c in act["cast"]]
    def good(u):
        f = int(total * u)
        seen = _heads(spec["camera"][f * 7:f * 7 + 7], [{**a, "f": a["f"][f * n:f * n + n]} for a in spec["actors"]], tall)
        score = sum(w * (s[1] if s else 0) for w, s in zip(weigh, seen)) - abs(u - .62) * .5
        for a, w, s in zip(spec["actors"], weigh, seen):
            p = dict(zip(acting.CHANNELS, a["f"][f * n:f * n + n]))
            score -= w * .6 * min(1, max(0, math.hypot(p["pitch"], p["roll"]) - 18) / 25)  # đang bơi nằm ngang thì trong một hình tĩnh trông như ngã
            if s and s[2] and s[1] < .3:  # chỉ thấy một mảng thân, không thấy mặt
                score -= 3 * max(0, min(1, s[2][2]) - max(0, s[2][0])) * max(0, min(1, s[2][3]) - max(0, s[2][1]))
        return score
    f = int(total * max((.62, *(i / 25 for i in range(2, 24))), key=good))
    return {**spec, "frames": 1, "camera": spec["camera"][f * 7:f * 7 + 7], "actors": [{**a, "f": a["f"][f * n:f * n + n]} for a in spec["actors"]]}


# ---- nét vẽ ------------------------------------------------------------------------
def ink(im: Image.Image) -> Image.Image:
    """Flat colours, dark outlines and dots in the shade."""
    U = min(im.size) / 720
    flat = im.filter(ImageFilter.MedianFilter(5))
    flat = ImageEnhance.Color(ImageEnhance.Contrast(Image.blend(flat, ImageOps.posterize(flat, 3), .2)).enhance(1.1)).enhance(1.25)
    grey = im.convert("L")
    line = ImageChops.subtract(grey.filter(ImageFilter.GaussianBlur(3.2 * U)), grey.filter(ImageFilter.GaussianBlur(.9 * U)))  # chỗ tối hơn xung quanh là nét
    line = line.point(lambda v: 255 - min(255, max(0, v - 7) * 16)).filter(ImageFilter.GaussianBlur(.5))
    step = max(4, round(7 * U))
    dot = Image.new("L", (step * 4, step * 4), 255)
    ImageDraw.Draw(dot).ellipse((step * .8, step * .8, step * 3.2, step * 3.2), fill=200)
    dot, dots = dot.resize((step, step), Image.LANCZOS), Image.new("L", im.size, 255)
    row = Image.new("L", (im.width, step), 255)
    for x in range(0, im.width, step):
        row.paste(dot, (x, 0))
    for y in range(0, im.height, step):
        dots.paste(row, (0, y))
    shade = grey.filter(ImageFilter.GaussianBlur(4 * U)).point(lambda v: min(255, max(0, 130 - v) * 5))
    dots = Image.composite(dots, Image.new("L", im.size, 255), shade)
    return ImageChops.multiply(flat, Image.merge("RGB", [ImageChops.multiply(line, dots)] * 3))


def _talk(im, sc, spec, lang) -> Image.Image:
    """Put the words on the picture: a bubble pointing at whoever speaks, or a caption box for the narrator, off every face."""
    W, H = im.size
    U, tall = min(W, H) / 720, H > W
    faces, bodies, mouth, mine = [], [], None, None
    for who, head in zip(sc["act"]["cast"], _heads(spec["camera"], spec["actors"], tall)):
        if not head or not head[1]:
            continue
        box = [v * k for v, k in zip(head[0], (W, H, W, H))]
        drop = (box[3] - box[1]) * .18  # cằm hay thấp hơn chỗ đo được, và lời không nên chạm miệng
        faces.append([box[0], box[1], box[2], box[3] + drop])
        if b := head[2]:
            bodies.append([min(k, max(0, v * k)) for v, k in zip(b, (W, H, W, H))])
        if who["name"] == sc["act"]["speaker"] and head[1] > .35:  # người nói khuất mặt thì bóng lời không chỉ vào ai
            mine = faces[-1]
            mouth = ((box[0] + box[2]) / 2, box[1] + (box[3] - box[1]) * .68, (box[2] - box[0]) / 2)
    says, text = sc["act"]["speaker"], sc["narration"].strip()
    fs = int((33 if len(text) < 130 else 28 if len(text) < 220 else 24) * U)
    wide = W * (.8 if tall else .34 if len(text) < 90 else .44)
    lines = media.wrap(text, lang, fs, wide)
    pad, lh, label = 20 * U, fs * 1.3, fs * .74
    w = max([media.width(x, lang, fs) for x in lines] + ([media.width(says, lang, int(label))] if says else [])) + 2 * pad
    h = lh * len(lines) + 1.5 * pad + (label * 1.35 if says else 0)
    m = 16 * U
    def bad(c):
        box = (c[0], c[1], c[0] + w, c[1] + h)
        over = lambda a: max(0, min(box[2], a[2]) - max(box[0], a[0])) * max(0, min(box[3], a[3]) - max(box[1], a[1]))
        hit = sum(over(f) / max(1, (f[2] - f[0]) * (f[3] - f[1])) for f in faces) + .22 * sum(over(b) for b in bodies) / (w * h)  # che mặt thì không, che thân thì hạn chế
        far = math.hypot((c[0] + w / 2 - mouth[0]) / W, (c[1] + h / 2 - mouth[1]) / H) if mouth else c[0] / W * .1 + c[1] / H * .2
        cross = 0
        if mouth:  # đuôi bóng không đi ngang mặt người khác
            a, b = min(max(mouth[0], box[0]), box[2]), min(max(mouth[1], box[1]), box[3])
            way = [(a + (mouth[0] - a) * i / 12, b + (mouth[1] - b) * i / 12) for i in range(13)]
            cross = sum(any(f[0] < u < f[2] and f[1] < v < f[3] for u, v in way) for f in faces if f is not mine)
        return hit * 5 + far + cross * 1.2 + (c[0] < 70 * U and box[3] > H - 60 * U)  # góc dưới bên trái là số khung
    x, y = min(((x, y) for x in {m + max(0, W - 2 * m - w) * i / 8 for i in range(9)} for y in {m + max(0, H - 2 * m - h) * i / 6 for i in range(7)}), key=bad)
    d, line, black = ImageDraw.Draw(im), 4 * U, (22, 20, 28)
    if says:
        r = min(h / 2, 34 * U)
        shape = lambda g: (x - g, y - g, x + w + g, y + h + g)
        tail = None
        if mouth:
            cx, cy = min(max(mouth[0], x + r + 14 * U), x + w - r - 14 * U), min(max(mouth[1], y + r), y + h - r)
            inside = x < mouth[0] < x + w and y < mouth[1] < y + h
            dx, dy = mouth[0] - cx, mouth[1] - cy
            far = math.hypot(dx, dy) or 1
            edge = min(mouth[2] / max(1e-6, abs(dx)), (mouth[1] - mine[1] if dy > 0 else mine[3] - mouth[1]) / max(1e-6, abs(dy)))
            k = max(0, 1 - max(mouth[2] * .75 / far, min(1, edge) * .8))  # dừng ngay trước mặt, không chạm mắt
            s = 15 * U
            tail = None if inside else [(cx - dy / far * s, cy + dx / far * s), (cx + dy / far * s, cy - dx / far * s), (cx + dx * k, cy + dy * k)]
        if tail:
            d.polygon(tail, fill=black)
            d.line([*tail, tail[0]], fill=black, width=int(line * 2), joint="curve")
        d.rounded_rectangle(shape(line), r + line, fill=black)
        d.rounded_rectangle(shape(0), r, fill=(255, 255, 255))
        if tail:
            d.polygon(tail, fill=(255, 255, 255))
    else:
        d.rectangle((x - line, y - line, x + w + line, y + h + line), fill=black)
        d.rectangle((x, y, x + w, y + h), fill=(255, 241, 190))
    ty = y + pad * .75
    if says:
        ty += label
        media.put(d, x + pad, ty, says, lang, int(label), (176, 48, 92), "left")
        ty += label * .35
    for i, ln in enumerate(lines):
        media.put(d, x + w / 2 if says else x + pad, ty + fs + i * lh, ln, lang, fs, black, "center" if says else "left")
    return im


WILL = {"ai_image": "Ảnh AI sẽ vẽ", "ai_video": "Clip AI sẽ quay", "blender": "Cảnh 3D", "model3d": "Mô hình 3D", "asset": "Tư liệu"}


def _card(sc, size, lang, pal, work: Path) -> Image.Image:
    """A scene without characters: its card or picture, with the words in a strip below."""
    (W, H), kind = size, sc["visual"]
    dark, mid = (media.rgb(c)[:3] for c in pal[:2])
    im, pic = Image.composite(Image.new("RGB", size, mid), Image.new("RGB", size, dark), Image.linear_gradient("L").resize(size)), None
    if sc.get("asset"):
        a, tmp = sc["asset"], work / "tu-lieu.png"
        try:
            src = db.DATA / a["file"]
            if a["kind"] == "clip":
                media.ff("-ss", sc.get("start", 0), "-i", src, "-frames:v", 1, tmp)
                src = tmp
            with Image.open(src) as got:
                pic = ink(media._cover(got.convert("RGB"), (0, 0, W, H)))
        except (media.RenderError, OSError) as e:
            db.log(f"Không đọc được tư liệu để vẽ khung truyện: {e}", "warn")
        finally:
            tmp.unlink(missing_ok=True)
    shown = {**sc, "visual": kind if kind in ("title", "points", "stat", "bars", "quote") else "title", "logo": None}
    n = max(len(sc["points"]), len(sc["bars"]), 1)
    im = (pic or im).convert("RGBA")
    im.alpha_composite(media.draw(shown, (1, (1,) * n, -1), [], size, lang, pal, bool(pic)))
    U = min(size) / 720
    fs, pad = int(30 * U), 22 * U
    rows = [(ln, (22, 20, 28)) for ln in media.wrap(sc["narration"].strip(), lang, fs, W - 2 * pad)]
    if kind in WILL:
        what = ", ".join(str(o.get("name") or o.get("shape") or "") for o in sc["objects"]).strip(", ") if kind == "blender" else "" if sc.get("asset") else sc["video_prompt"]
        rows += [(ln, (110, 92, 40)) for ln in media.wrap(f"{WILL[kind]}{': ' + what[:160] if what else ''}", "vi", fs, W - 2 * pad)[:2]]
    out = Image.new("RGB", (W, int(H + 1.4 * pad + len(rows) * fs * 1.32)), (255, 241, 190))
    out.paste(im.convert("RGB"), (0, 0))
    d = ImageDraw.Draw(out)
    d.line((0, H, W, H), fill=(22, 20, 28), width=int(5 * U))
    for i, (ln, color) in enumerate(rows):
        media.put(d, pad, H + pad * .7 + fs + i * fs * 1.32, ln, lang, fs, color, "left")
    return out


# ---- chờ chủ kênh xem ----------------------------------------------------------------
def first(v) -> bool:
    """Does this video still need its comic looked at before it may be filmed?"""
    return bool(config.get("comic_first")) and not v["demo"] and v["comic"] != "ok"


def waits(v) -> bool:
    return v["status"] == "scripted" and v["comic"] == "wait" and first(v)
