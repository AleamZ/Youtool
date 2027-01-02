"""Turns a script into finished files: scene animation, 3D shots, AI clips, captions, thumbnail."""
import hashlib
import json
import math
import os
import random
import shutil
import subprocess
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

import httpx
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

from . import accounts, activity, ai, config, db, gen, stage, unity, voice

FPS = 30
FAL = os.environ.get("YOUTOOL_FAL_API", "https://queue.fal.run")
PALETTES = [("#0b1026", "#1d3b8b", "#ffb703"), ("#10231c", "#1f7a5c", "#ffd166"), ("#23102b", "#7b2d8b", "#5ce1e6"),
            ("#2a1210", "#a63d2f", "#ffe0a3"), ("#101820", "#33576b", "#ff7a59")]
FAMILY = {"en": "DejaVu Sans", "ja": "Noto Sans CJK JP", "ko": "Noto Sans CJK KR", "zh": "Noto Sans CJK SC", "th": "Noto Sans Thai", "hi": "Noto Sans Devanagari"}
WIN_FONT = {"ja": "YuGothB.ttc", "ko": "malgunbd.ttf", "zh": "msyhbd.ttc", "th": "LeelaUIb.ttf", "hi": "NirmalaB.ttf"}
NO_SPACE = ("ja", "zh", "th")


class RenderError(Exception):
    pass


def ff(*args, timeout=3600, **kw):
    p = subprocess.run(["ffmpeg", "-y", "-v", "error", *map(str, args)], capture_output=True, timeout=timeout, **kw)
    if p.returncode:
        raise RenderError("ffmpeg: " + p.stderr.decode(errors="replace")[-400:])


# ---- chữ ------------------------------------------------------------------
@lru_cache
def _face(lang: str) -> tuple[str, int, frozenset]:
    if lang == "ar":
        lang = "en"  # DejaVu có đủ chữ Ả Rập lẫn Latin
    if os.name == "nt":
        f, idx = str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / WIN_FONT.get(lang, "arialbd.ttf")), 0
        if not Path(f).exists():
            f = str(Path(f).with_name("arialbd.ttf"))
    else:
        name = FAMILY.get(lang, "Noto Sans") + ":bold"
        f, i = subprocess.run(["fc-match", "-f", "%{file}|%{index}", name], capture_output=True, text=True, timeout=30).stdout.split("|")
        idx = int(i) & 0xFFFF
    return f, idx, frozenset(TTFont(f, fontNumber=idx, lazy=True).getBestCmap())


@lru_cache(maxsize=256)
def _font(path, idx, size):
    return ImageFont.truetype(path, size, index=idx)


def _runs(text, lang, size):
    """Split into pieces so characters missing from the language font fall back to a general one."""
    main, spare = _face(lang), _face("en")
    out = []
    for ch in text:
        face = main if ord(ch) in main[2] or ord(ch) not in spare[2] else spare
        if out and (out[-1][1] is face or unicodedata.category(ch) in ("Mn", "Mc", "Zs")):
            out[-1][0] += ch
        else:
            out.append([ch, face])
    return [(t, _font(f[0], f[1], size)) for t, f in out]


def width(text, lang, size):
    return sum(f.getlength(t) for t, f in _runs(text, lang, size))


def wrap(text, lang, size, max_w):
    units = [w + " " for w in text.split()]
    if lang in NO_SPACE:
        units = []
        for ch in text:
            if units and unicodedata.category(ch) == "Mn":
                units[-1] += ch
            else:
                units.append(ch)
    lines, cur = [], ""
    for u in units:
        if cur and width((cur + u).rstrip(), lang, size) > max_w:
            lines.append(cur.rstrip())
            cur = ""
        cur += u
    return lines + ([cur.rstrip()] if cur.strip() else [])


def fit(text, lang, size, max_w, max_lines):
    while True:
        lines = wrap(text, lang, size, max_w)
        if size <= 24 or (len(lines) <= max_lines and all(width(x, lang, size) <= max_w for x in lines)):
            return lines[:max_lines], size
        size = int(size * .9)


def put(d, x, y, text, lang, size, fill, align="center", stroke=0):
    w = width(text, lang, size)
    x -= {"center": w / 2, "left": 0, "right": w}[align]
    for t, f in _runs(text, lang, size):
        d.text((x, y), t, font=f, fill=fill, anchor="ls", stroke_width=stroke, stroke_fill=(0, 0, 0, fill[3] if len(fill) > 3 else 255))
        x += f.getlength(t)


def rgb(h, a=255):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) + (a,)


def ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


# ---- vẽ từng cảnh ---------------------------------------------------------
def scene_state(sc, t, dur, caps):
    """Everything that changes on screen at time t. Same state means the previous frame is reused."""
    n = max(len(sc["points"]), len(sc["bars"]), 1)
    step = min(1.2, dur * .6 / n)
    items = tuple(round(ease((t - .4 - i * step) / .6), 2) for i in range(n))
    cap = next((i for i, c in enumerate(caps) if c[0] <= t < c[1]), -1)
    return round(ease(t / .6), 2), items, cap


def draw(sc, state, caps, size, lang, pal, over_video):
    W, H = size
    U = min(W, H) / 1080
    tall = H > W
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    head, items, cap = state
    white, accent = rgb("#ffffff", int(255 * head)), rgb(pal[2])
    kind = sc["visual"]
    big = kind in ("title", "quote")
    margin = W * .09
    align = "right" if lang == "ar" else "left"
    edge = W - margin if lang == "ar" else margin
    lines, fs = fit("" if kind == "act" else sc["heading"], lang, int((104 if big else 66) * U), W - 2 * margin, 4 if big else 2)
    lh = fs * 1.25
    if kind == "act":
        y = 0
    elif over_video:
        y = H * .16 if tall else H * .82 - lh * (len(lines) - 1)
        top = y - fs * 1.4
        d.rounded_rectangle((margin * .5, top, W - margin * .5, top + lh * len(lines) + fs * .8), 24 * U, fill=(0, 0, 0, int(150 * head)))
    elif big:
        y = H * .47 - lh * (len(lines) - 1) / 2
    else:
        y = H * (.2 if tall else .19)
    y0 = y
    for ln in lines:
        put(d, W / 2 if big or over_video else edge, y + (1 - head) * 40 * U, ln, lang, fs, white, "center" if big or over_video else align)
        y += lh
    if not over_video:
        bar = (W * .16 if big else W * .1) * head
        by = y - lh * .55
        x0 = W / 2 - bar / 2 if big else (edge - bar if lang == "ar" else edge)
        d.rounded_rectangle((x0, by, x0 + bar, by + 9 * U), 4 * U, fill=accent)
        if kind == "quote":
            put(d, W / 2, y0 - fs * .9, "“", "en", int(200 * U), rgb(pal[2], int(255 * head)))
    if kind == "points":
        y = max(y + 40 * U, H * .36)
        for i, p in enumerate(sc["points"][:4]):
            k = items[i]
            pl, ps = fit(p, lang, int(58 * U), W - 2 * margin - 110 * U, 2)
            col, s = rgb("#ffffff", int(255 * k)), 1 if lang != "ar" else -1
            cx = edge + s * 32 * U
            d.ellipse((cx - 32 * U, y - 48 * U, cx + 32 * U, y + 16 * U), fill=rgb(pal[2], int(255 * k)))
            put(d, cx, y - 2 * U, str(i + 1), "en", int(38 * U), rgb(pal[0], int(255 * k)))
            for j, ln in enumerate(pl):
                put(d, edge + s * (100 + (1 - k) * 50) * U, y + j * ps * 1.2, ln, lang, ps, col, align)
            y += 90 * U + ps * 1.2 * (len(pl) - 1) + 45 * U
    elif kind == "stat":
        st, ss = fit(sc["stat"], lang, int(300 * U), W - 2 * margin, 1)
        put(d, W / 2, H * .6, st[0] if st else "", lang, max(8, int(ss * (.7 + .3 * items[0]))), rgb(pal[2], int(255 * items[0])))
    elif kind == "bars":
        bars = sc["bars"][:6]
        peak = max([b["value"] for b in bars] + [1e-9])
        base, area, slot = H * (.72 if tall else .8), H * (.34 if tall else .42), (W - 2 * margin) / len(bars)
        for i, b in enumerate(bars):
            k, x = items[i], margin + slot * (i + .5)
            h = max(6 * U, area * b["value"] / peak * k)
            bw = min(slot * .3, 130 * U)
            d.rounded_rectangle((x - bw, base - h, x + bw, base), 12 * U, fill=accent if b["value"] == peak else rgb("#ffffff", 170))
            put(d, x, base - h - 18 * U, f"{b['value']:g}", "en", int(42 * U), rgb("#ffffff", int(255 * k)))
            ll, ls = fit(b["label"], lang, int(38 * U), slot * .92, 2)
            for j, ln in enumerate(ll):
                put(d, x, base + 52 * U + j * ls * 1.15, ln, lang, ls, rgb("#ffffff"))
    if cap >= 0:  # chỉ Shorts mới in phụ đề lên hình
        cl, cs = fit(caps[cap][2], lang, int(62 * U), W * .84, 2)
        for j, ln in enumerate(cl):
            put(d, W / 2, H * .82 + j * cs * 1.25, ln, lang, cs, rgb("#ffffff"), stroke=max(2, int(6 * U)))
    if sc.get("logo"):
        stamp(im, sc["logo"], lang)
    return im


@lru_cache(8)
def _mark(path, when, box) -> Image.Image:
    im = Image.open(path).convert("RGBA")
    im.thumbnail(box, Image.LANCZOS)
    return im


def stamp(im, path: Path, lang):
    """The product's logo in the top corner."""
    U = min(im.size) / 1080
    m = _mark(str(path), path.stat().st_mtime, (int(260 * U), int(110 * U)))
    gap = int(40 * U)
    im.paste(m, (gap if lang == "ar" else im.width - gap - m.width, gap if im.width > im.height else int(im.height * .035)), m)


# ---- nguồn hình 3D và AI --------------------------------------------------
def _cache(kind, spec) -> Path:
    p = db.DATA / "clips"
    p.mkdir(parents=True, exist_ok=True)
    return p / f"{kind}-{hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:20]}.mp4"


def unity_spec(kind, size, pal, seconds, objects=(), model=None) -> dict:
    n = PALETTES.index(pal) if pal in PALETTES else 0
    return {"v": 1, "kind": kind, "width": size[0], "height": size[1], "fps": FPS, "frames": seconds * FPS, "seed": n + 1,
            "dark": pal[0], "mid": pal[1], "accent": pal[2], "objects": [dict(o) for o in objects][:8], **({"model": model.name} if model else {})}


def is_3d(sc) -> bool:
    return sc["visual"] == "blender" and bool(config.get("use_blender")) or sc["visual"] == "model3d" and bool(sc.get("glb"))


def unity_shot(sc, size, pal) -> dict:
    return unity_spec("shot", size, pal, 8, model=sc["glb"]) if sc.get("glb") else unity_spec("shot", size, pal, 6, sc["objects"])


def act_shots(script, clips, size, pid, work: Path, lang="") -> dict:
    """Every scene the product's characters act in, worked out frame by frame. Scene number -> what Unity needs."""
    from . import acting, local
    tall, rigs, meshes, out = size[1] > size[0], {}, {}, {}
    def mesh(n, rig):
        if (n, rig) not in meshes:
            try:
                meshes[n, rig] = local.glb(pid or 0, n, rig).name
            except (ValueError, OSError) as e:
                if rig:
                    raise RenderError(str(e)) from None
                meshes[n, rig] = ""  # thiếu một món trang trí thì vẫn quay
                db.log(f"Bỏ một món trong bối cảnh: {e}", "warn")
        return meshes[n, rig]
    todo = [(i, sc["act"]) for i, sc in enumerate(script["scenes"]) if sc["visual"] == "act" and not (work / f"s{i:02}.mkv").exists()]
    for n in dict.fromkeys(a["model"] for _, act in todo for a in act["cast"]):
        try:
            rigs[n] = acting.rig(pid or 0, n)
        except ValueError as e:
            raise RenderError(str(e)) from None
    local.glbs(pid or 0, [(n, True) for n in rigs] + [(n, False) for _, act in todo for n in [x["model"] for x in act["place"]["pieces"] + (act.get("things") or [])] + act["place"]["scatter"]])
    for i, act in todo:
        said, marks = clips[i]
        guess = isinstance(said, float)  # chưa đọc thành tiếng thì đoán theo độ dài câu, miệng để mở
        secs = (said if guess else voice.duration(said)) + .35 + act["pause"]
        p = acting.perform(act, rigs, secs, tall, () if not act.get("speaker") else [(.5, .2, 1.0) if not any(a["name"] == act["speaker"] and "sad" in a["actions"] for a in act["cast"]) else (.28, -.15, 1.0)] * int(said * acting.FILM) if guess else voice.lips(said, marks, acting.FILM), lang == "ar")
        actors = []
        for a, f in zip(act["cast"], p["cast"]):
            g = rigs[a["model"]]
            actors.append({"mesh": mesh(a["model"], True), "height": a["height"] if g["body"] not in ("fish", "whale", "ray") else a["height"] * g["size"][1] / max(g["size"]),
                           **{k: g[k] for k in ("body", "waist", "neck", "neckX", "head", "eyes", "mouth")}, "wide": round(.5 * g["size"][0] / max(.01, g["size"][1]), 3), "f": f})
        out[i] = {"v": unity.stamp(), "kind": "act", "width": size[0], "height": size[1], "fps": acting.FILM, "frames": p["frames"], "seed": act["n"] + 1, "dark": "", "mid": "", "accent": "",
                  "look": acting.look(act["place"], tall), "props": [{**{k: v for k, v in x.items() if k != "model"}, "mesh": m} for x in p["things"] + acting.props(act["place"], tall, p["things"]) if (m := mesh(x["model"], False))],
                  "actors": actors, "camera": p["camera"], "logo": p["logo"]}
    return out


def _bin(name, rig=False) -> str:
    """The unpacked numbers of a model, made on first use."""
    glb = db.DATA / "models" / name
    out = glb.with_suffix(".act2.bin" if rig else ".bin")
    if not out.exists():
        tmp = out.with_suffix(".part")
        gen.unpack(glb, tmp, rig)
        tmp.replace(out)
    return str(out.resolve())


def act_cache(spec) -> Path:
    """Where the film of an acted scene is kept. Each engine keeps its own."""
    return _cache("blender", {**spec, "v": stage.stamp()}) if stage.films() else _cache("unity", spec)


def _grade(s) -> list:
    return ["-vf", "eq=contrast=1.06:saturation=1.1,vignette=PI/11"] if s["kind"] == "act" else []


def act_clips(specs: list[dict]) -> None:
    """Film the acted scenes that are not in the cache yet, with the engine the owner chose."""
    if not stage.films():
        return unity_clips(specs)
    todo = {act_cache(s).with_suffix(""): (act_cache(s), s) for s in specs if not act_cache(s).exists()}
    if not todo:
        return

    def each(c):
        out, s = todo[Path(c["folder"])]
        tmp = out.with_suffix(".part.mp4")
        ff("-framerate", s["fps"], "-i", Path(c["folder"]) / "f_%04d.jpg", *_grade(s), "-c:v", "libx264", "-crf", 15, "-preset", "fast", "-pix_fmt", "yuv420p", tmp)
        tmp.replace(out)
        shutil.rmtree(c["folder"], ignore_errors=True)
    todo = {out.resolve(): v for out, v in todo.items()}
    stage.render([_unpacked(s) | {"folder": str(out)} for out, (_, s) in todo.items()], each)


def _unpacked(s) -> dict:
    return {**s, **{k: [{**x, "mesh": _bin(x["mesh"], True)} for x in s[k]] for k in ("actors", "props") if k in s}}


def unity_clips(specs: list[dict]) -> None:
    """Render what is not in the cache yet. One Unity start serves them all, since starting it is the slow part."""
    todo = {out: s for s in specs if not (out := _cache("unity", s)).exists()}
    if not todo:
        return
    activity.say(f"Unity đang quay {len(todo)} cảnh")
    broken = None
    try:
        unity.render([{**_unpacked(s), "folder": str(out.with_suffix("").resolve()), "mesh": _bin(s["model"]) if "model" in s else ""} for out, s in todo.items()], max(2400, sum(s["frames"] for s in todo.values())))
    except unity.UnityError as e:
        broken = e
    for out, s in todo.items():
        if broken and len(list(out.with_suffix("").glob("f_*.jpg"))) != s["frames"]:
            continue  # cảnh đã quay đủ thì giữ lại, lần sau chỉ quay phần còn thiếu
        tmp, work = out.with_suffix(".part.mp4"), out.with_suffix("")
        ff("-framerate", s["fps"], "-i", work / "f_%04d.jpg", *_grade(s), "-c:v", "libx264", "-crf", 15, "-preset", "fast", "-pix_fmt", "yuv420p", tmp)
        tmp.replace(out)
        shutil.rmtree(work, ignore_errors=True)
    if broken:
        raise broken


def unity_stills(shots: dict[Path, dict]) -> None:
    """One picture per shot, for the comic. Pictures taken before a failure are kept."""
    jobs = {out: {**_unpacked(s), "folder": str(out.with_suffix("").resolve()), "mesh": ""} for out, s in shots.items()}
    try:
        if unity.stage():
            unity.render(list(jobs.values()))
        else:
            stage.render(list(jobs.values()), samples=16)
    finally:
        for out, s in jobs.items():
            if (got := Path(s["folder"]) / "f_0001.jpg").exists():
                got.replace(out)
            shutil.rmtree(s["folder"], ignore_errors=True)


def unity_prepare(script, size, pal, acts=None) -> bool:
    """Render every 3D shot of a video plus its moving background before the scenes are put together."""
    if acts and not stage.films() and not unity.stage():
        raise RenderError("Cảnh có nhân vật diễn cần Blender hoặc Unity. Mở Cài đặt > Dựng hình để cài và bật cảnh 3D")
    if acts and stage.films():
        try:
            act_clips(list(acts.values()))
        except stage.StageError as e:
            raise RenderError(str(e)) from None
        acts = None
    plain = unity.chosen()
    if not plain and not acts:
        return False
    try:
        unity_clips(list((acts or {}).values()) + ([unity_spec("backdrop", size, pal, 10)] if any(s["visual"] != "act" for s in script["scenes"]) else []) + [unity_shot(s, size, pal) for s in script["scenes"] if is_3d(s)])
        return plain
    except (unity.UnityError, gen.GenError, RenderError, OSError) as e:
        if acts:  # không thay phim bằng thẻ chữ
            out = RenderError(f"Unity chưa dựng được cảnh nhân vật: {e}")
            out.wait = getattr(e, "wait", 0)
            raise out from None
        db.log(f"Không dựng được bằng Unity, chuyển sang cách khác: {e}", "warn")
        return False


def unity_cached(sc, size, pal) -> Path | None:
    out = _cache("unity", unity_shot(sc, size, pal) if is_3d(sc) else unity_spec("backdrop", size, pal, 10))
    return out if out.exists() else None


def blender_clip(sc, size, pal) -> Path:
    """A seamless 4-second 3D loop. Cached, so every language version shares it."""
    q = float(os.environ.get("YOUTOOL_BLENDER_QUALITY", "1"))
    tall = size[1] > size[0]
    w, h = (int(540 * q) // 2 * 2, int(960 * q) // 2 * 2) if tall else (int(960 * q) // 2 * 2, int(540 * q) // 2 * 2)
    bg = [(int(pal[1][i:i + 2], 16) / 255) ** 2.2 for i in (1, 3, 5)]
    spec = {"objects": sc["objects"][:8], "width": w, "height": h, "fps": 15, "frames": 60, "samples": max(4, int(24 * q)), "bg": bg}
    if sc.get("glb"):
        spec |= {"objects": [], "model": str(sc["glb"].resolve()), "frames": 120}
    url = config.get("render_node_url")
    out = _cache("node" if url else "blender", spec)
    if out.exists():
        return out
    tmp = out.with_suffix(".part.mp4")
    if url:  # máy dựng riêng (Unity hoặc GPU): nhận JSON, trả về MP4
        tok = config.get("render_node_token")
        r = httpx.post(url, json={**spec, "heading": sc["heading"]}, timeout=1800, headers={"Authorization": f"Bearer {tok}"} if tok else {})
        if r.status_code >= 400:
            raise RenderError(f"Máy dựng hình trả lỗi {r.status_code}")
        tmp.write_bytes(r.content)
        voice.duration(tmp)
    else:
        if not shutil.which("blender"):
            raise RenderError("Chưa cài Blender")
        work = out.with_suffix("")
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir()
        (work / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        p = subprocess.run(["blender", "-b", "--factory-startup", "--python-exit-code", "3", "-P", str(Path(__file__).with_name("blender_scene.py")),
                            "--", str(work / "spec.json"), str(work / "f_")], capture_output=True, text=True, timeout=3600)
        if p.returncode or len(list(work.glob("f_*.png"))) != spec["frames"]:
            raise RenderError("Blender lỗi: " + (p.stderr or p.stdout)[-300:])
        ff("-framerate", 15, "-i", work / "f_%04d.png", "-vf", "hqdn3d=3:3:4:4", "-c:v", "libx264", "-crf", 16, "-pix_fmt", "yuv420p", tmp)
        shutil.rmtree(work)
    tmp.replace(out)
    return out


def image_clip(sc, size) -> Path:
    """An AI picture with a slow, seamless zoom."""
    pic = gen.image(sc["video_prompt"], size[1] > size[0])
    out = _cache("image", [pic.name, size])
    if not out.exists():
        W, H, n = *size, 20 * FPS
        tmp = out.with_suffix(".part.mp4")
        ff("-i", pic, "-vf", f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase:flags=lanczos,crop={W * 2}:{H * 2},"
           f"zoompan=z='1.07-0.07*cos(2*PI*on/{n})':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={n}:s={W}x{H}:fps={FPS},setsar=1",
           "-frames:v", n, "-c:v", "libx264", "-preset", "fast", "-crf", 17, "-pix_fmt", "yuv420p", tmp)
        tmp.replace(out)
    return out


def logo(pid) -> Path | None:
    a = db.one("SELECT file FROM assets WHERE project_id=? AND kind='logo' ORDER BY id DESC LIMIT 1", pid) if pid else None
    f = a and db.DATA / a["file"]
    return f if f and f.exists() else None


def pick_assets(script, pid) -> dict:
    """Attach the project's real pictures and footage. A clip used again shows another part of it unless the script names the second."""
    scenes, used = [], {}
    for s in script["scenes"]:
        if s["visual"] == "asset":
            n, _, at = s["video_prompt"].strip().lstrip("#").partition("@")
            if n[:1] == "m" and n[1:].isdigit():  # mô hình 3D của chính sản phẩm
                from . import local
                try:
                    s = {**s, "visual": "model3d", "glb": local.glb(pid or 0, int(n[1:]))}
                except (ValueError, OSError) as e:
                    db.log(f"Dùng cảnh chữ thay cho mô hình của sản phẩm: {e}", "warn")
                scenes.append(s)
                continue
            a = db.one("SELECT * FROM assets WHERE id=? AND project_id=? AND kind!='logo'", int(n) if n.isdigit() else 0, pid or 0)
            if a and (db.DATA / a["file"]).exists():
                used[n] = i = used.get(n, -1) + 1
                room = max(0.0, (a["duration"] or 0) - 8)
                try:
                    start = min(max(0.0, float(at)), max(0.0, (a["duration"] or 0) - 1))
                except ValueError:
                    start = (i * .382 + .05) % 1 * room  # mỗi lần một đoạn khác, trải đều cả clip
                s = {**s, "asset": a, "start": round(start, 1)}
            else:
                db.log(f"Không thấy tư liệu {s['video_prompt']}, dùng cảnh chữ", "warn")
        scenes.append(s)
    return {**script, "scenes": scenes}


def asset_clip(sc, size, dur) -> Path:
    """Real material filling the frame. When its shape is too different, a blurred copy fills the rest instead of cutting half of it away."""
    a, (W, H) = sc["asset"], size
    src, clip = db.DATA / a["file"], a["kind"] == "clip"
    secs = math.ceil(dur) + 1 if clip else 20
    out = _cache("asset", [a["file"], size, sc["start"], secs])
    if out.exists():
        return out
    ratio = (a["width"] / a["height"]) / (W / H)
    near = .7 < ratio < 1.45
    if near:
        vf = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1[p]"
    else:
        fw, fh = (int(W * 1.35) // 2 * 2, -2) if ratio > 1 else (-2, int(H * .94) // 2 * 2)  # ảnh ngang trên khung dọc được phóng thêm một chút
        vf = (f"[0:v]split[x][y];[x]scale={W // 8}:{H // 8}:force_original_aspect_ratio=increase,crop={W // 8 // 2 * 2}:{H // 8 // 2 * 2},gblur=sigma=7,eq=brightness=-0.15,scale={W}:{H}[b];"
              f"[y]scale={fw}:{fh}:flags=lanczos,crop='min(iw,{W})':'min(ih,{H})'[f];[b][f]overlay=(W-w)/2:(H-h)/2,setsar=1[p]")
    tmp = out.with_suffix(".part.mp4")
    enc = ["-c:v", "libx264", "-preset", "fast", "-crf", 17, "-pix_fmt", "yuv420p", "-an", tmp]
    if clip:
        ff("-ss", sc["start"], "-t", secs, "-i", src, "-filter_complex", vf + f";[p]fps={FPS}[v]", "-map", "[v]", *enc)
    else:
        n = secs * FPS
        ff("-i", src, "-filter_complex", vf + f";[p]scale={W * 2}:{H * 2},zoompan=z='1.05-0.05*cos(2*PI*on/{n})':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={n}:s={W}x{H}:fps={FPS}[v]",
           "-map", "[v]", "-frames:v", n, *enc)
    tmp.replace(out)
    return out


def order_models(script) -> dict:
    """Get the AI 3D models first, so Unity can render every 3D shot in one start."""
    scenes = []
    for s in script["scenes"]:
        if s["visual"] == "model3d" and "glb" not in s:
            try:
                s = {**s, "glb": gen.model(s["video_prompt"])}
            except (gen.GenError, httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                db.log(f"Dùng cảnh chữ thay cho mô hình 3D: {e or type(e).__name__}", "warn")
        scenes.append(s)
    return {**script, "scenes": scenes}


def ai_clip(sc, size, dur) -> Path:
    model = config.get("fal_model")
    spec = {"model": model, "prompt": sc["video_prompt"], "duration": str(max(3, min(15, math.ceil(dur)))),
            "aspect_ratio": "9:16" if size[1] > size[0] else "16:9"}
    out = _cache("ai", {k: v for k, v in spec.items() if k != "duration"})
    if out.exists():
        return out
    key = config.get("fal_key")
    if not key:
        raise RenderError("Chưa nhập fal.ai key")
    ticket = out.with_suffix(".json")
    if not ticket.exists():
        if ai.used("clip")["n"] >= config.get("cap_ai_clips"):
            raise RenderError("Hết hạn mức clip AI trong ngày")

        def order():
            r = httpx.post(f"{FAL}/{model}", headers={"Authorization": f"Key {config.get('fal_key')}"}, json={k: v for k, v in spec.items() if k != "model"}, timeout=60)
            if r.status_code >= 400:
                raise RenderError(f"fal.ai trả lỗi {r.status_code}: {r.text[:200]}")
            ticket.write_text(json.dumps({**r.json(), "acc": accounts.current()}), encoding="utf-8")  # nhớ yêu cầu đã trả tiền để khởi động lại không đặt hai lần
            ai.record("clip", float(spec["duration"]), 0, model)
        accounts.run("fal_key", order)
    t = json.loads(ticket.read_text(encoding="utf-8"))
    with accounts.using(accounts.of(t.get("acc"))):  # hỏi lại đúng tài khoản đã đặt
        head = {"Authorization": f"Key {config.get('fal_key')}"}
    for _ in range(180):
        st = httpx.get(t["status_url"], headers=head, timeout=60).json()
        if st.get("status") == "COMPLETED":
            break
        time.sleep(float(os.environ.get("YOUTOOL_POLL", "5")))
    else:
        raise RenderError("Clip AI chưa xong sau 15 phút")
    res = {} if st.get("error") else httpx.get(t["response_url"], headers=head, timeout=60).json()
    if not (res.get("video") or {}).get("url"):
        ticket.unlink()
        raise RenderError("Clip AI thất bại: " + str(st.get("error") or res)[:200])
    tmp = out.with_suffix(".part.mp4")
    with httpx.stream("GET", res["video"]["url"], timeout=300, follow_redirects=True) as r, open(tmp, "wb") as f:
        r.raise_for_status()
        for b in r.iter_bytes():
            f.write(b)
    tmp.replace(out)
    ticket.unlink()
    return out


# ---- ghép video -----------------------------------------------------------
def render_scene(sc, audio, caps, size, lang, pal, out: Path, in_unity=False):
    if out.exists():
        return
    W, H = size
    dur = voice.duration(audio) + .35 + (sc["act"]["pause"] if sc["visual"] == "act" else 0)
    clip, back, sc = None, None, dict(sc)
    try:
        if is_3d(sc):
            clip = in_unity and unity_cached(sc, size, pal) or blender_clip(sc, size, pal)
        elif sc["visual"] == "ai_video" and config.get("use_ai_video"):
            clip = ai_clip(sc, size, dur)
        elif sc["visual"] == "ai_image" and config.get("use_ai_image"):
            clip = image_clip(sc, size)
        elif sc.get("asset"):
            clip = asset_clip(sc, size, dur)
    except (RenderError, gen.GenError, httpx.HTTPError, subprocess.TimeoutExpired, ValueError, KeyError) as e:
        db.log(f"Dùng cảnh chữ thay cho {sc['visual']}: {e}", "warn")
    if not clip and sc["visual"] in ("blender", "ai_video", "ai_image", "model3d", "asset"):
        sc["visual"] = "title"
    if sc["visual"] == "act":
        clip = act_cache(sc["shot"])
    if in_unity and not clip:
        back = unity_cached({"visual": ""}, size, pal)  # cảnh chữ và biểu đồ nằm trên nền động
    out.with_suffix(".clip").write_text(str(clip or ""), encoding="utf-8")
    if clip or back:
        bg = ["-stream_loop", "-1", "-i", clip or back]
        base = f"[0:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1[b]"
    else:
        c0, c1 = pal[0].replace("#", "0x"), pal[1].replace("#", "0x")
        bg = ["-f", "lavfi", "-i", f"gradients=s={W}x{H}:r={FPS}:c0={c0}:c1={c1}:x0=0:y0=0:x1={W}:y1={H}:speed=0.008:d={dur + 1}"]
        base = "[0:v]setsar=1[b]"
    tmp = out.with_suffix(".part.mkv")
    burn = caps if H > W else []
    cmd = ["ffmpeg", "-y", "-v", "error", *map(str, bg), "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", str(audio), "-filter_complex", f"{base};[b][1:v]overlay=shortest=1:format=auto,format=yuv420p[v];[2:a]aresample=48000,aformat=channel_layouts=stereo,apad[a]",
           "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-r", str(FPS), "-c:a", "pcm_s16le", str(tmp)]
    err = open(out.with_suffix(".log"), "w+b")
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err)
    last, buf = None, b""
    try:
        for n in range(math.ceil(dur * FPS) + 1):
            st = scene_state(sc, n / FPS, dur, burn)
            if st != last:
                buf, last = draw(sc, st, burn, size, lang, pal, bool(clip)).tobytes(), st
            p.stdin.write(buf)
        p.stdin.close()
    except BrokenPipeError:
        pass
    finally:
        rc = p.wait(timeout=600)
    if rc:
        err.seek(0)
        raise RenderError("ffmpeg: " + err.read().decode(errors="replace")[-400:])
    tmp.replace(out)


def narrate(script, lang, work: Path, pid=None) -> list[tuple[Path, list]]:
    out, prev, last = [], "", None
    cast = voice.casting(script, lang, pid)
    for i, sc in enumerate(script["scenes"]):
        f = work / f"a{i:02}.mp3"
        activity.say(f"Đọc lời cảnh {i + 1}/{len(script['scenes'])}")
        who = cast.get((sc.get("act") or {}).get("speaker", ""))
        out.append((f, voice.speak(sc["narration"], lang, f, prev if who == last else "", who)))
        prev, last = sc["narration"], who
    return out


def build(script, lang, fmt, seed, work: Path, pid=None) -> dict:
    """Full render for one language. Finished scenes are kept, so a restart continues where it stopped."""
    work.mkdir(parents=True, exist_ok=True)
    size = (1080, 1920) if fmt == "short" else (1920, 1080)
    pal = PALETTES[seed % len(PALETTES)]
    clips = narrate(script, lang, work, pid)
    activity.say("Chuẩn bị hình ảnh")
    script, mark = pick_assets(order_models(script), pid), logo(pid)
    acts = act_shots(script, clips, size, pid, work, lang)
    in_unity = unity_prepare(script, size, pal, acts)
    chunks, at = [], 0.0
    for i, (sc, (aud, caps)) in enumerate(zip(script["scenes"], clips)):
        seg = work / f"s{i:02}.mkv"
        activity.say(f"Ghép cảnh {i + 1}/{len(clips)}")
        render_scene({**sc, "logo": mark if (acts.get(i) or {}).get("logo", True) else None, "shot": acts.get(i)}, aud, caps, size, lang, pal, seg, in_unity)
        chunks += [(at + a, at + b, x) for a, b, x in caps]
        at += voice.duration(seg)
    activity.say("Ghép video và ảnh bìa")
    lst = work / "list.txt"
    lst.write_text("".join(f"file 's{i:02}.mkv'\n" for i in range(len(clips))), encoding="utf-8")
    out = work / "video.mp4"
    music = sorted((db.DATA / "music").glob("*.mp3"))
    mus = ["-stream_loop", "-1", "-i", random.Random(seed).choice(music)] if music else []
    af = ("[1:a]volume=0.09[m];[0:a][m]amix=inputs=2:duration=first:normalize=0," if music else "[0:a]") + "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]"
    ff("-f", "concat", "-safe", 0, "-i", lst, *mus, "-filter_complex", af, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
       "-movflags", "+faststart", work / "video.part.mp4")
    (work / "video.part.mp4").replace(out)
    (work / "video.srt").write_text(voice.srt(chunks), encoding="utf-8")
    thumbs = thumbnail(script["thumbnail_text"], lang, fmt, seed, work, mark=mark)
    return {"video_path": str(out), "srt_path": str(work / "video.srt"), "thumb_path": str(thumbs[0]), "duration": voice.duration(out)}


def dub(script, lang, main_work: Path, work: Path, pid=None) -> dict:
    """A dubbed audio track that matches the main video's timing scene by scene."""
    work.mkdir(parents=True, exist_ok=True)
    clips = narrate(script, lang, work, pid)
    chunks, at, parts = [], 0.0, []
    for i, (aud, caps) in enumerate(clips):
        slot = voice.duration(main_work / f"s{i:02}.mkv")
        speed = min(2.0, max(1.0, voice.duration(aud) / max(.5, slot - .1)))
        part = work / f"d{i:02}.wav"
        ff("-i", aud, "-af", f"atempo={speed:.4f},aresample=48000,apad", "-ac", 2, "-t", f"{slot:.3f}", part)
        parts.append(f"file '{part.name}'\n")
        chunks += [(at + a / speed, at + min(b / speed, slot), x) for a, b, x in caps if a / speed < slot]
        at += slot
    (work / "list.txt").write_text("".join(parts), encoding="utf-8")
    ff("-f", "concat", "-safe", 0, "-i", work / "list.txt", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000", "-c:a", "aac", "-b:a", "192k", work / "dub.m4a")
    (work / "video.srt").write_text(voice.srt(chunks), encoding="utf-8")
    return {"audio_path": str(work / "dub.m4a"), "srt_path": str(work / "video.srt"), "duration": voice.duration(work / "dub.m4a")}


THUMBS = 3


def _still(work: Path, n: int) -> Image.Image | None:
    """The n-th different clip of the video, without captions or text on it."""
    clips = [c for f in sorted(work.glob("s*.clip")) if (c := f.read_text(encoding="utf-8")) and Path(c).exists()]
    clips = list(dict.fromkeys(clips))
    if not clips:
        return None
    c = clips[n * max(1, len(clips) // THUMBS) % len(clips)]
    ff("-ss", round(voice.duration(c) * .6, 2), "-i", c, "-frames:v", 1, work / "grab.png")
    return Image.open(work / "grab.png").convert("RGB")


def _cover(im, box):
    w, h = box[2] - box[0], box[3] - box[1]
    k = max(w / im.width, h / im.height)
    im = im.resize((math.ceil(im.width * k), math.ceil(im.height * k)))
    x, y = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


def thumbnail(text, lang, fmt, seed, work: Path, name="thumb-{}.jpg", mark=None) -> list[Path]:
    """Three clearly different covers to choose from: text at the bottom, a solid colour panel, large centred text."""
    W, H = (1080, 1920) if fmt == "short" else (1280, 720)
    U, tall, out = min(W, H) / 720, H > W, []
    for n in range(THUMBS):
        pal = PALETTES[(seed + n) % len(PALETTES)]
        dark, mid, bright = (rgb(p)[:3] for p in pal)
        still = _still(work, n)
        im = Image.new("RGB", (W, H), mid)
        if still:
            im.paste(_cover(still, (0, 0, W, H)))
        d = ImageDraw.Draw(im)
        if n == 0:
            im.paste(Image.new("RGB", (W, H), dark), (0, 0), Image.linear_gradient("L").resize((W, H)).point(lambda v: int(v * .85)))
            lines, fs = fit(text, lang, int(150 * U), W * .88, 3)
            y = H * .9 - fs * 1.12 * (len(lines) - 1)
            d.rectangle((W * .06, y - fs * 1.25, W * .06 + 160 * U, y - fs * 1.25 + 14 * U), fill=bright)
            for i, ln in enumerate(lines):
                put(d, W * .06, y + i * fs * 1.12, ln, lang, fs, rgb(pal[2] if i == len(lines) - 1 else "#ffffff"), "left", stroke=int(5 * U))
        elif n == 1:
            box = (0, int(H * .58), W, H) if tall else (0, 0, int(W * .56), H)
            d.rectangle(box, fill=bright)
            d.rectangle((0, box[1] - 12 * U, W, box[1]) if tall else (box[2], 0, box[2] + 12 * U, H), fill=dark)
            lines, fs = fit(text, lang, int(150 * U), (box[2] - box[0]) * .86, 4)
            y = (box[1] + box[3]) / 2 - fs * 1.12 * (len(lines) - 1) / 2 + fs * .35
            for i, ln in enumerate(lines):
                put(d, box[0] + (box[2] - box[0]) * .07, y + i * fs * 1.12, ln, lang, fs, dark, "left")
        else:
            im.paste(Image.new("RGB", (W, H), dark), (0, 0), Image.new("L", (W, H), 120 if still else 255))
            edge = int(16 * U)
            d.rectangle((edge, edge, W - edge, H - edge), outline=bright, width=edge)
            lines, fs = fit(text, lang, int(190 * U), W * .84, 4)
            y = H / 2 - fs * 1.12 * (len(lines) - 1) / 2 + fs * .35
            for i, ln in enumerate(lines):
                put(d, W / 2, y + i * fs * 1.12, ln, lang, fs, rgb("#ffffff" if i % 2 == 0 else pal[2]), stroke=int(7 * U))
        if mark:
            stamp(im, mark, lang)
        f = work / name.format(n + 1)
        im.save(f, quality=90, format="JPEG")
        out.append(f)
    return out


def check(path, fmt, lang) -> list[str]:
    """Technical checks before anything can be uploaded."""
    p = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path], capture_output=True, text=True, timeout=60)
    info = db.loads(p.stdout, {})
    st = {s["codec_type"]: s for s in info.get("streams", [])}
    bad = []
    if "video" not in st or "audio" not in st:
        return [f"{lang}: file thiếu hình hoặc tiếng"]
    want = (1080, 1920) if fmt == "short" else (1920, 1080)
    if (st["video"]["width"], st["video"]["height"]) != want:
        bad.append(f"{lang}: sai kích thước hình")
    dur = float(info["format"]["duration"])
    if fmt == "short" and dur > 180:
        bad.append(f"{lang}: Shorts dài quá 3 phút")
    if abs(float(st["video"].get("duration", dur)) - float(st["audio"].get("duration", dur))) > 1:
        bad.append(f"{lang}: hình và tiếng lệch nhau")
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-vn", "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True, timeout=600)
    vol = [ln for ln in p.stderr.splitlines() if "mean_volume" in ln]
    if not vol or float(vol[0].split("mean_volume:")[1].split()[0]) < -45:
        bad.append(f"{lang}: gần như không có tiếng")
    return bad
