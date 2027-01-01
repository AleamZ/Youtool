"""Stories acted by a product's own 3D characters. The AI directs in words (who, where, which gesture, which camera);
this file turns that into positions, gestures and camera moves for every frame, and Unity only plays them back."""
import json
import math
import random
import re
from typing import Literal

from PIL import Image, ImageDraw, ImageFont
from pydantic import Field, model_validator

from . import ai, config, db, unity
from .schemas import M

BODIES = Literal["mermaid", "jelly", "human", "fish", "whale", "ray", "other"]
SPOTS = {"center": (0, 0), "left": (-1.3, 0), "right": (1.3, 0), "far_left": (-3, 1.2), "far_right": (3, 1.2), "back": (0, 3.4), "back_left": (-2.8, 4), "back_right": (2.8, 4),
         "off_left": (-6.2, .8), "off_right": (6.2, .8), "off_back": (1.5, 14), "above": (.4, 1.4)}
SET = {"center": (0, 6), "left": (-7, 4.5), "right": (7, 4.5), "back": (0, 14), "back_left": (-10, 12), "back_right": (10, 12), "far_left": (-18, 21), "far_right": (18, 21), "far": (0, 29)}
Spot = Literal["center", "left", "right", "far_left", "far_right", "back", "back_left", "back_right", "off_left", "off_right", "off_back", "above"]
Action = Literal["idle", "talk", "wave", "nod", "shake", "point", "cheer", "laugh", "surprised", "think", "sad", "sleep", "sing", "dance", "spin", "hug", "look_around"]
Camera = Literal["wide", "two_shot", "medium", "close", "follow", "orbit", "push_in", "reveal", "low_angle", "high_angle"]


class Role(M):
    name: str = Field(description="Tên nhân vật dùng trong truyện")
    model: str = Field(description="Mã mô hình trong dien_vien, ví dụ 'm12'")
    height: float = Field(description="Chiều cao hoặc chiều dài, mét. Nhân vật chính 1.6, bạn nhỏ 0.6-1.2, cá voi 5-7")


class SetPiece(M):
    model: str = Field(description="Mã mô hình trong boi_canh")
    spot: Literal["center", "left", "right", "back", "back_left", "back_right", "far_left", "far_right", "far"]
    size: float = Field(description="Cạnh dài nhất, mét: nhà 7-9, tháp 14-18, cổng 8, đồ vật 1-3")


class Place(M):
    name: str
    kind: Literal["underwater", "outdoor", "studio"]
    light: Literal["day", "dusk", "night"]
    pieces: list[SetPiece] = Field(description="2-7 món lớn dựng cảnh, chủ yếu ở phía sau và hai bên")
    scatter: list[str] = Field(description="2-6 mã món nhỏ (cây, san hô, đá, đèn) để rải quanh")


class Acting(M):
    who: str = Field(description="Tên nhân vật trong roles")
    start: Spot
    end: Spot = Field(description="Khác start thì nhân vật di chuyển tới đó")
    actions: list[Action] = Field(description="1-3 cử chỉ theo thứ tự, khớp với lời kể")
    look_at: str = Field(description="Tên nhân vật đang nhìn, hoặc 'camera', hoặc ''")


class Shot(M):
    place: str = Field(description="Tên một bối cảnh trong places")
    narration: str = Field(description="Lời kể của cảnh, 1-3 câu")
    cast: list[Acting] = Field(description="1-4 nhân vật có mặt")
    camera: Camera
    focus: str = Field(description="Tên nhân vật máy quay theo, '' là tất cả")
    pause: float = Field(description="Số giây diễn không lời sau lời kể, 0-3")


class Story(M):
    title: str
    description: str
    tags: list[str]
    thumbnail_text: str = Field(description="2-5 từ")
    roles: list[Role] = Field(description="1-5 nhân vật")
    places: list[Place] = Field(description="1-3 bối cảnh")
    shots: list[Shot]

    @model_validator(mode="after")
    def joined(self):
        who, where = {r.name for r in self.roles}, {p.name for p in self.places}
        if not 1 <= len(self.shots) <= 30:
            raise ValueError("truyện cần 1-30 cảnh")
        for i, s in enumerate(self.shots, 1):
            if s.place not in where:
                raise ValueError(f"cảnh {i}: không có bối cảnh '{s.place}' trong places")
            if not s.narration.strip():
                raise ValueError(f"cảnh {i} thiếu lời kể")
            if not s.cast or len(s.cast) > 4 or any(a.who not in who or not a.actions for a in s.cast):
                raise ValueError(f"cảnh {i}: cast cần 1-4 nhân vật có trong roles, mỗi nhân vật có ít nhất một cử chỉ")
        return self


class Rig(M):
    front: int = Field(description="Hình nào thấy khuôn mặt hoặc mặt trước của vật: 0, 1, 2 hay 3")
    body: BODIES = Field(description="mermaid: thân người đuôi cá; jelly: thân người với tua sứa hoặc bạch tuộc; human: hai chân; fish: cá nằm ngang; whale: cá voi, cá heo; ray: cá đuối dang cánh; other: còn lại")
    waist: float = Field(description="Ở hình mặt trước: vạch dọc (0 dưới, 100 trên) nơi thân nối với đuôi, tua hoặc chân")
    neck: float = Field(description="Vạch dọc của cổ, dưới cằm")
    head_x: float = Field(description="Vạch ngang (0 trái, 100 phải) của giữa khuôn mặt")
    head_half: float = Field(description="Nửa bề rộng của đầu kể cả tóc, theo vạch")


class Eyes(M):
    visible: bool = Field(description="True nếu thấy rõ hai mắt đang mở nhìn về phía trước")
    left_x: float
    left_y: float
    right_x: float
    right_y: float
    half_w: float = Field(description="Nửa bề rộng một mắt, kể cả viền mi")
    half_h: float = Field(description="Nửa chiều cao một mắt, kể cả viền mi")


# ---- dự án có diễn viên không ------------------------------------------------------
def can_act() -> bool:
    import shutil
    return unity.chosen() and bool(shutil.which("blender"))


def actors(pid) -> list[dict]:
    return db.q("SELECT id,rel,name,what,use,role FROM files WHERE project_id=? AND kind='model' AND state='done' AND role IN('character','creature') AND use>1 ORDER BY role='creature',use DESC,rank=0,rank,rel", pid)


def sets(pid) -> list[dict]:
    return db.q("SELECT id,rel,name,what,use,role FROM files WHERE project_id=? AND kind='model' AND state='done' AND role IN('building','prop') ORDER BY use DESC,rank=0,rank,rel", pid)


def style(p) -> str:
    """story | explain. Left on automatic, a project tells stories as soon as the AI knows its characters."""
    want = db.loads(p["settings"], {}).get("style", "") if p else ""
    if p and want in ("", "story") and can_act() and any(a["role"] == "character" for a in actors(p["id"])):
        return "story"
    return "story_wait" if p and want == "story" else "explain"


STYLE = ("\nKIỂU VIDEO: phim ngắn 3D dựng bằng Unity, do chính các nhân vật có sẵn của sản phẩm diễn. Mỗi video là một câu chuyện nhỏ hoặc một khoảnh khắc đáng yêu, hài hước, hồi hộp trong thế giới của sản phẩm: "
         "có nhân vật muốn điều gì đó, gặp trở ngại, có diễn biến bất ngờ và kết rõ. Không làm video giải đáp, hỏi đáp, hướng dẫn, danh sách mẹo, so sánh hay thẻ chữ.\n")


def style_note(p) -> str:
    return STYLE if style(p).startswith("story") else ""


def prompt(v, p, lang) -> str:
    from . import engine, local
    about = f"{v['title']} {v['angle']}"
    its = engine.product(p, about)
    row = lambda x: {"ma": f"m{x['id']}", "ten": x["name"] or local._stem(x["rel"]), "la_gi": x["what"][:160]}
    want = set(w for w in local._words(about) if len(w) > 2)
    hit = lambda x: -len(want & set(local._words(f"{x['rel'].rsplit('/', 1)[-1]} {x['name']} {x['what']}")))
    its.pop("mo_hinh_3d_trong_san_pham", None)
    size = "5-8 cảnh, tổng lời kể 80-120 từ, dưới 55 giây" if v["format"] == "short" else "16-26 cảnh, tổng lời kể 450-800 từ"
    return (f"Viết một phim ngắn 3D bằng {config.LANGS[lang]}: '{v['title']}'. Góc nhìn: {v['angle']}\nĐộ dài: {size}." + STYLE + engine.ABOUT
            + "Cách làm:\n- Chỉ dùng mô hình trong dien_vien làm roles và trong boi_canh làm pieces, scatter; ghi đúng mã.\n"
              "- Có một người kể chuyện. Nhân vật không mấp máy môi, nên lời thoại đặt trong lời kể, ngắn, tự nhiên như kể cho bạn nghe.\n"
              "- Hành động phải thấy được trên hình: kể 'bơi tới' thì start khác end, kể 'vẫy tay' thì có wave, kể 'nhìn' thì có look_at. Đừng kể điều mà cử chỉ và bối cảnh không diễn được.\n"
              "- Cảnh đầu có chuyện xảy ra ngay, không giới thiệu. Đổi máy quay giữa các cảnh: toàn cảnh, hai người, cận mặt, đi theo.\n"
              "- Nhân vật giữ vị trí hợp lý giữa các cảnh liền nhau cùng bối cảnh. Hai nhân vật nói chuyện thì đứng left và right, nhìn nhau.\n"
              "- Tên gọi, tính cách và thế giới theo kien_thuc; không bịa tính năng. Cảnh cuối có lời mời nhẹ nhàng, không đọc liên kết.\n"
            + engine.data({"du_an": its, "dien_vien": [row(x) for x in sorted(actors(p["id"]), key=hit)[:60]], "boi_canh": [row(x) for x in sorted(sets(p["id"]), key=hit)[:70]]}))


def _num(code: str) -> int:
    m = re.fullmatch(r"m?(\d+)", code.strip().lower().lstrip("#"))
    return int(m[1]) if m else 0


def script(s: dict, pid) -> dict:
    """A story as an ordinary script, so captions, voices, translation, editing and covers work as they always did."""
    have = {x["id"]: x for x in actors(pid)}
    stuff = {x["id"]: x for x in sets(pid)}
    if not have:
        raise ValueError("Dự án chưa có nhân vật 3D nào được nhận ra")
    roles, spare = {}, [i for i in have]
    for r in s["roles"]:
        i = _num(r["model"])
        if i not in have:  # AI ghi sai mã: lấy nhân vật cùng tên, không có thì nhân vật nổi bật chưa dùng
            i = next((k for k, x in have.items() if x["name"] and x["name"].lower() in r["name"].lower()), next((k for k in spare if k not in [z["model"] for z in roles.values()]), spare[0]))
        roles[r["name"]] = {"name": r["name"], "model": i, "height": round(max(.15, min(12.0, r["height"])), 2)}
    places = {}
    for p in s["places"]:
        places[p["name"]] = {"name": p["name"], "kind": p["kind"], "light": p["light"], "pieces": [{"model": _num(x["model"]), "spot": x["spot"], "size": round(max(.3, min(24.0, x["size"])), 1)} for x in p["pieces"] if _num(x["model"]) in stuff][:8],
                             "scatter": [n for x in p["scatter"] if (n := _num(x)) in stuff][:6]}
    scenes = []
    for i, c in enumerate(s["shots"]):
        cast = {a["who"]: {**roles[a["who"]], **{k: a[k] for k in ("start", "end", "look_at")}, "actions": a["actions"][:3]} for a in c["cast"]}  # mỗi người một lần
        scenes.append({"narration": c["narration"], "visual": "act", "heading": c["place"][:60], "points": [], "stat": "", "bars": [], "objects": [], "video_prompt": "",
                       "act": {"place": places[c["place"]], "cast": list(cast.values()), "camera": c["camera"], "focus": c["focus"], "pause": round(max(0.0, min(3.0, c["pause"])), 1), "n": i}})
    return {"title": s["title"], "description": s["description"], "tags": s["tags"], "thumbnail_text": s["thumbnail_text"], "sources": [], "realistic_ai": False, "scenes": scenes, "story": s}


def told(s: dict) -> dict:
    """The story behind a script, with any words the owner changed since."""
    return {**s["story"], **{k: s[k] for k in ("title", "description", "tags", "thumbnail_text")}, "shots": [{**a, "narration": b["narration"]} for a, b in zip(s["story"]["shots"], s["scenes"])]}


# ---- AI đọc cơ thể của một nhân vật ------------------------------------------------
def _ruler(im: Image.Image) -> Image.Image:
    im = im.convert("RGB")
    d, font, (w, h) = ImageDraw.Draw(im, "RGBA"), ImageFont.load_default(15), im.size
    for k in range(0, 101, 5):
        x, y, strong = w * k / 100, h - h * k / 100, k % 10 == 0
        d.line((x, 0, x, h), fill=(0, 0, 0, 90 if strong else 35))
        d.line((0, y, w, y), fill=(0, 0, 0, 90 if strong else 35))
        if strong:
            d.text((x + 2, h - 18), str(k), fill=(200, 0, 0, 255), font=font)
            d.text((2, min(h - 18, y)), str(k), fill=(0, 0, 200, 255), font=font)
    return im


def plain_rig(size=(1, 1, 1)) -> dict:
    return {"front": 0, "body": "other", "waist": .4, "neck": .6, "neckX": 0.0, "head": .2, "eyes": [], "size": list(size)}


def rig(pid, xid) -> dict:
    """Where the waist, neck and eyes of a character are. The AI reads them once from straight-on pictures with a ruler on them."""
    from . import engine, local
    x = db.one("SELECT * FROM files WHERE id=? AND project_id=? AND kind='model'", xid, pid)
    if not x:
        raise ValueError(f"Dự án không có mô hình m{xid}")
    if x["rig"]:
        return json.loads(x["rig"])
    shots, size = local.sides(x)
    tmp = db.DATA / "tam-anh"
    tmp.mkdir(exist_ok=True)
    files = []
    try:
        for i, im in enumerate(shots):
            files.append(tmp / f"rig-{xid}-{i}.jpg")
            _ruler(im).save(files[-1], quality=90)
        r = ai.ask(Rig, engine.RULES, "Bốn hình là một mô hình 3D trong game chụp thẳng từ bốn phía, theo thứ tự 0, 1, 2, 3. Trên hình có thước từ 0 đến 100: số đỏ theo chiều ngang, số xanh theo chiều dọc tính từ dưới lên. "
                   "Đọc các vị trí trên hình mặt trước, thật sát. Nhìn kỹ dưới phần đuôi để phân biệt đuôi cá, tua sứa và hai chân.\n" + engine.data({"ten": x["name"], "la_gi": x["what"], "file": x["rel"]}), "đọc dáng nhân vật", files)
        n = r.front if 0 <= r.front <= 3 else 0
        wide, tall, deep = size
        if n % 2:
            wide, deep = deep, wide
        full = max(size)
        at = lambda px, py: (-(px - 50) / 100 * full / tall, (py - 50) / 100 * full / tall + .5)  # nhìn từ phía trước, bên phải của hình là -x của nhân vật
        out = {**plain_rig((wide, tall, deep)), "front": n, "body": r.body, "neckX": at(r.head_x, 0)[0], "head": max(.05, min(.45, r.head_half / 100 * full / tall))}
        out["waist"], out["neck"] = max(.05, min(.75, at(0, r.waist)[1])), max(.2, min(.9, at(0, r.neck)[1]))
        if out["neck"] < out["waist"] + .08:
            out["neck"] = min(.9, out["waist"] + .2)
        if r.body in ("mermaid", "jelly", "human"):
            out["eyes"] = _eyes(shots[n], out, full / tall, files, tmp / f"rig-{xid}-mat.jpg", x)
    finally:
        for f in files:
            f.unlink(missing_ok=True)
    out = {k: [round(a, 4) for a in v] if isinstance(v, list) else round(v, 4) if isinstance(v, float) else v for k, v in out.items()}
    db.update("files", xid, rig=json.dumps(out), turn=n * 90)
    return out


def _eyes(im, r, scale, files, path, x) -> list[float]:
    """A second, closer look at the face, because blinking in the wrong place looks worse than not blinking."""
    from . import engine
    w = im.width
    half = min(.5, r["head"] * 1.15, 1 - r["neck"] + .05) / scale * w  # nửa cạnh của ô cắt, pixel
    cx, cy = w * (.5 - r["neckX"] / scale), w * (.5 - ((r["neck"] + min(.32, r["head"] * .9)) - .5) / scale)
    box = [int(cx - half), int(cy - half), int(cx + half), int(cy + half)]
    face = im.crop(box).resize((900, 900), Image.LANCZOS)
    _ruler(face).save(path, quality=92)
    files.append(path)
    e = ai.ask(Eyes, engine.RULES, "Khuôn mặt một nhân vật 3D, có thước 0-100: số đỏ theo chiều ngang, số xanh theo chiều dọc tính từ dưới lên. Đọc thật sát tâm và kích thước của hai mắt. "
               "left là mắt ở bên trái của hình. Mắt nhắm, bị che hay không rõ thì visible=false và các số là 0.\n" + engine.data({"ten": x["name"]}), "đọc mắt nhân vật", [path])
    if not e.visible or not 1 < e.half_w < 25 or not 1 < e.half_h < 25 or not 0 < e.left_x < e.right_x < 100 or abs(e.left_y - e.right_y) > 15:
        return []
    side = box[2] - box[0]
    px = lambda u: -((box[0] + u / 100 * side) / w - .5) * scale
    py = lambda u: (.5 - (box[1] + (1 - u / 100) * side) / w) * scale + .5
    rx, ry = e.half_w / 100 * side / w * scale * 1.08, e.half_h / 100 * side / w * scale * 1.08
    return [px(e.left_x), py(e.left_y), rx, ry, px(e.right_x), py(e.right_y), rx, ry]


# ---- dàn cảnh: từng khung hình ------------------------------------------------------
CHANNELS = "x y z yaw pitch roll sp sy sr hp hy hr lid amp phase lux luy luz lfx lfy lfz lw rux ruy ruz rfx rfy rfz rw".split()  # cùng thứ tự với YouToolPuppet.C
SWIMS = ("mermaid", "jelly", "ray", "fish", "whale")
LOOKS = {  # nước hoặc trời, đỉnh vòm, nắng, bóng, ánh nền trên và dưới, đất sáng và tối, độ nắng, vân nắng, tia nắng
    ("underwater", "day"): ("#2fa8cc", "#9fe6f0", "#fff4d6", "#b3a2d2", "#b9ecf7", "#f7e0d6", "#fbe0c6", "#d3b4bd", 1.1, .3, .26),
    ("underwater", "dusk"): ("#bc8aaa", "#ffd0b0", "#ffd1bd", "#a68fc4", "#ffd3dc", "#e5cfe0", "#ffdcc4", "#bfa3c6", 1.05, .2, .15),
    ("underwater", "night"): ("#4d5494", "#8b93dd", "#c6ccff", "#7f7fc4", "#a9b2f0", "#8f8cc4", "#b9b6de", "#7875ac", .9, .12, .07),
    ("outdoor", "day"): ("#bfe6fb", "#5fb2f0", "#fff4dc", "#a9a3d0", "#cfeaff", "#e8e4cf", "#a5d977", "#7fbd68", 1.12, 0, 0),
    ("outdoor", "dusk"): ("#ffcfa8", "#a98ad0", "#ffd0a0", "#a68fc4", "#ffd6cf", "#d8c6d6", "#c9c47e", "#98975f", 1.05, 0, 0),
    ("outdoor", "night"): ("#3b4580", "#171d45", "#c0caff", "#7579bb", "#8f9ae0", "#6f74ac", "#5f7fa0", "#456488", .85, 0, 0),
}
FILM = 30  # số khung mỗi giây của chuyển động


def _ease(u):
    u = max(0.0, min(1.0, u))
    return u * u * u * (u * (6 * u - 15) + 10)


def _bell(t, a, b, soft=.4):
    """1 inside a stretch of time, easing in and out at its ends."""
    soft = min(soft, (b - a) / 2.01) or 1e-6
    return _ease((t - a) / soft) * _ease((b - t) / soft)


def _wrap(a):
    return (a + 180) % 360 - 180


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def look(place, tall) -> dict:
    kind, light = place["kind"] if place["kind"] != "studio" else "outdoor", place["light"]
    sky, top, sun, shade, up, low, g1, g2, power, caustic, rays = LOOKS[kind, light]
    if place["kind"] == "studio":
        g1 = g2 = sky
    sea = kind == "underwater"
    return {"place": place["kind"], "sky": sky, "top": top, "sun": sun, "shade": shade, "ambientTop": up, "ambientLow": low, "ground": g1, "groundDark": g2, "sunPower": power, "sunYaw": 28, "sunPitch": 50,
            "caustic": caustic, "rays": rays, "bubbles": 1.0 if sea else 0.0, "fogFrom": 12 if sea else 30, "fogTo": 62 if sea else 130}


def props(place, tall) -> list[dict]:
    """Large pieces on their marks, small ones strewn around, and always a clear view from the camera to the actors."""
    out, rnd, k = [], random.Random(place["name"]), .62 if tall else 1
    taken = []
    for p in place["pieces"]:
        x, z = SET[p["spot"]]
        x, z = x * k, z * (1.3 if tall else 1) + max(0, p["size"] - 8) * .45  # khung dọc hẹp: lùi nhà ra sau mới thấy trọn
        while any(math.hypot(x - a, z - b) < (p["size"] + s) * .42 for a, b, s in taken):  # hai món cùng chỗ thì lùi dần ra sau
            z, x = z + 2, x * 1.15 + (1 if x >= 0 else -1)
        taken.append((x, z, p["size"]))
        out.append({"model": p["model"], "x": x, "y": 0, "z": z, "yaw": math.degrees(math.atan2(-x * .8, -6 - z)), "size": p["size"]})
    for i in range(64 if place["scatter"] else 0):
        for _ in range(20):
            near = i < 16  # vài món nhỏ ở hai bên phía trước cho nền cát đỡ trống
            x, z, size = (rnd.uniform(-6, 6), rnd.uniform(-5, 3), rnd.choice((.3, .45, .6, .8))) if near else (rnd.uniform(-20, 20), rnd.uniform(1, 30), rnd.choice((.8, 1.1, 1.6, 2.3)))
            if abs(x) > ((.9 if tall and z < -1 and size < .5 else 1.5 if tall else 3.5) if near else 3.4 * (.8 if tall else 1)) + size / 2 or z > 9 + size:
                if all(math.hypot(x - a, z - b) > (size + s) * .42 for a, b, s in taken):
                    taken.append((x, z, size))
                    out.append({"model": place["scatter"][i % len(place["scatter"])], "x": x, "y": 0, "z": z, "yaw": rnd.uniform(0, 360), "size": size})
                    break
    return [{k: round(v, 3) if isinstance(v, float) else v for k, v in p.items()} for p in out]


def _arms(act, s, e, c):
    """Where the upper arm and forearm point (outwards, up, forwards) while a gesture lasts."""
    sin = math.sin
    L, R = {
        "wave": (None, ((.7, .45, .3), (.25 + .38 * sin(9.5 * s), 1, .25))),
        "point": (None, ((.5, .1, .8), (.3, .15, 1))),
        "cheer": (((.6, .8, .2), (.2 + .18 * sin(8 * s), 1, .1)),) * 2,
        "talk": (((.45, -.6, .5), (.35 + .2 * sin(2.3 * s + 1), .1 + .35 * sin(2.7 * s + 2), .9)), ((.45, -.55, .5), (.35 + .25 * sin(2.3 * s), .2 + .4 * sin(3.1 * s), .9))),
        "think": (None, ((.25, -.55, .6), (-.3, 1, .45))),
        "laugh": (((.3, -.5, .6), (-.45, .1, .8)),) * 2,
        "surprised": (((.65, .05, .5), (.3, 1, .45)),) * 2,
        "sing": (((.8, .1 + .1 * sin(1.6 * s), .5), (.7, .45, .6)),) * 2,
        "hug": (((.35, 0, 1), (-.3, .12, 1)),) * 2,
        "dance": (((.7, .5 * sin(6.02 * s), .4), (.3, .7 + .5 * sin(6.02 * s), .4)), ((.7, -.5 * sin(6.02 * s), .4), (.3, .7 - .5 * sin(6.02 * s), .4))),
        "spin": (((.95, .2, .1), (.95, .35, .1)),) * 2,
    }.get(act, (None, None))
    for side, pose in (("l", L), ("r", R)):
        if pose:
            for i, ax in enumerate("xyz"):
                c[f"{side}u{ax}"], c[f"{side}f{ax}"] = pose[0][i], pose[1][i]
            c[side + "w"] = e


def _gesture(act, s, long, e, h, c):
    sin = math.sin
    _arms(act, s, e, c)
    if act == "talk":
        c["hp"] += e * (3 * sin(5.1 * s) + 2 * sin(3.3 * s)); c["hr"] += e * 4 * sin(1.9 * s); c["sy"] += e * 4 * sin(1.3 * s)
    elif act == "wave":
        c["hr"] -= e * 7; c["sr"] -= e * 4
    elif act == "nod":
        c["hp"] += e * (6 + 11 * sin(6.5 * s)) * _ease(2.2 - s)
    elif act == "shake":
        c["hy"] += e * 20 * sin(7 * s) * _ease(2.4 - s)
    elif act == "cheer":
        c["y"] += e * .14 * h * abs(sin(4.6 * s)); c["hp"] -= e * 8; c["sr"] += e * 4 * sin(4.6 * s)
    elif act == "laugh":
        c["hp"] += e * (-9 + 4 * sin(13 * s)); c["sp"] += e * (-4 + 3 * sin(13 * s)); c["y"] += e * .012 * h * sin(13 * s); c["lid"] = -e if e > .02 else c["lid"]  # âm: mắt cười
    elif act == "surprised":
        pop = math.exp(-2.2 * s)
        c["y"] += e * .16 * h * sin(min(1, s / .5) * math.pi) * (s < .5); c["sp"] -= e * (4 + 8 * pop); c["hp"] -= e * (4 + 6 * pop); c["lid"] = 0
    elif act == "think":
        c["hr"] += e * 9; c["hp"] -= e * 6; c["hy"] += e * 10 * sin(.9 * s)
    elif act == "sad":
        c["hp"] += e * 17; c["sp"] += e * 9; c["y"] -= e * .03 * h; c["lid"] = max(c["lid"], e * .4)
    elif act == "sleep":
        c["lid"] = max(c["lid"], e); c["hp"] += e * (13 + 2 * sin(1.3 * s)); c["sp"] += e * (5 + 2 * sin(1.3 * s)); c["roll"] += e * 5 * sin(.6 * s)
    elif act == "sing":
        c["hr"] += e * 8 * sin(1.9 * s); c["hp"] -= e * 8; c["sr"] += e * 4 * sin(1.9 * s); c["y"] += e * .02 * h * sin(1.9 * s)
    elif act == "dance":
        b = 2 * math.pi * 115 / 60 * s
        c["sr"] += e * 10 * sin(b / 2); c["sy"] += e * 15 * sin(b / 4); c["hr"] -= e * 8 * sin(b / 2); c["y"] += e * .06 * h * abs(sin(b / 2)); c["roll"] += e * 5 * sin(b / 2)
    elif act == "spin":
        u = _ease(s / min(1.25, long))
        c["yaw"] += 360 * u; c["y"] += .2 * h * sin(math.pi * u)
    elif act == "hug":
        c["sp"] += e * 8; c["hr"] += e * 7
    elif act == "look_around":
        c["hy"] += e * 34 * sin(1.5 * s); c["sy"] += e * 9 * sin(1.5 * s - .3)


def perform(act, rigs, secs, tall) -> dict:
    """Frame-by-frame numbers for every actor and the camera. rigs: model number -> what `rig` returned."""
    frames, dt, sea = max(2, math.ceil(secs * FILM)), 1 / FILM, act["place"]["kind"] == "underwater"
    k, rnd, cast = .48 if tall else 1, random.Random(act["n"] * 31 + len(act["cast"])), []
    used = {"start": [], "end": []}
    for i, a in enumerate(act["cast"]):
        g, ends = rigs.get(a["model"]) or plain_rig(), {}
        tall_h = a["height"] if g["body"] not in ("fish", "whale", "ray") else a["height"] * g["size"][1] / max(g["size"])  # với cá, số mét là chiều dài
        for w in ("start", "end"):
            x, z = SPOTS[a[w]]
            x = x * (.72 if tall else 1) if a[w].startswith("off") else x * k * max(1, a["height"] / 1.8)
            while any(math.hypot(x - u, z - v) < .5 * (a["height"] + b) * k ** .5 for u, v, b in used[w]):  # không đứng chồng lên nhau
                x, z = x + .45 * (1 if x >= 0 else -1), z + .35
            used[w].append((x, z, a["height"]))
            ends[w] = (x, (.22 * a["height"] + .1 if sea else 0) + (1.6 if a[w] == "above" else 1.2 if a[w].startswith("off") and sea else 0), z)
        dist = math.dist(ends["start"], ends["end"])
        speed = 3.1 if sea or g["body"] in SWIMS else 1.9
        trip = _clamp(dist / speed, .9, max(1.0, secs * (.6 if len(a["actions"]) > 1 or a["actions"][0] != "idle" else .85))) if dist > .05 else 0
        leave = a["end"].startswith("off") and not a["start"].startswith("off")  # đi khỏi cảnh thì diễn xong mới đi
        t0 = max(0.0, secs - trip - .1) if leave else i * .18
        cast.append({"a": a, "g": g, "h": tall_h, **ends, "t0": t0, "trip": trip, "acts": (0.0, t0) if leave else (max(.15, t0 + trip * .82), secs + .6), "phase": rnd.uniform(0, 6.28), "f": []})
    # đường đi, trước tiên, vì máy quay và ánh nhìn cần biết mọi người ở đâu
    for c in cast:
        (x0, y0, z0), (x1, y1, z1) = c["start"], c["end"]
        arc = min(.5, math.dist(c["start"], c["end"]) * .08) * (1 if sea else .0)
        def where(t, c=c, x0=x0, y0=y0, z0=z0, x1=x1, y1=y1, z1=z1, arc=arc, enter=c["a"]["start"].startswith("off"), leave=c["a"]["end"].startswith("off")):
            s = _clamp((t - c["t0"]) / c["trip"], 0, 1) if c["trip"] else 1.0
            u = s ** 2.2 if leave else 1 - (1 - s) ** 2.2 if enter else _ease(s)  # từ ngoài vào thì đã có đà, đi ra thì nhanh dần
            return x0 + (x1 - x0) * u, y0 + (y1 - y0) * u + arc * math.sin(math.pi * u), z0 + (z1 - z0) * u - arc * 1.6 * math.sin(math.pi * u)
        c["path"] = [where(f * dt) for f in range(frames + 1)]
    cam = _camera(act, cast, frames, secs, tall)
    by = {c["a"]["name"]: c for c in cast}
    for c in cast:
        _animate(c, by, cam, frames, dt, secs, sea, rnd)
    return {"frames": frames, "camera": [round(v, 4) for row in cam for v in row], "cast": [[round(v, 4) for v in c["f"]] for c in cast]}


def _animate(c, by, cam, frames, dt, secs, sea, rnd):
    a, g, h = c["a"], c["g"], c["h"]
    swim, human = g["body"] in SWIMS, g["body"] in ("mermaid", "jelly", "human")
    acts = a["actions"] if c["acts"][1] - c["acts"][0] > .6 else a["actions"][:1]
    part = (c["acts"][1] - c["acts"][0]) / len(acts)
    friend = by.get(a["look_at"]) if a["look_at"] != a["name"] else None
    blink, lids = rnd.uniform(.6, 2.2), []
    while blink < secs + 1:
        lids.append(blink)
        blink += .32 if rnd.random() < .2 else rnd.uniform(2.4, 4.8)
    yaw = None
    spun, turn, head, flow, phase = 0.0, 0.0, [0.0, 0.0], 0.0, c["phase"]
    for f in range(frames):
        t, (x, y, z), nxt = f * dt, c["path"][f], c["path"][f + 1]
        v = [(b - q) / dt for q, b in zip((x, y, z), nxt)]
        fast = math.hypot(v[0], v[2])
        o = dict.fromkeys(CHANNELS, 0.0)
        eye = cam[f][:3]
        face = math.degrees(math.atan2(eye[0] - x, eye[2] - z))
        to = friend["path"][f] if friend else None
        rest = face + _clamp(_wrap(math.degrees(math.atan2(to[0] - x, to[2] - z)) - face), -70, 70) * .35 if to else face  # nhìn nhau nhưng vẫn để khán giả thấy mặt
        go = math.degrees(math.atan2(v[0], v[2])) if fast > .05 else rest
        want = rest + _wrap(go - rest) * _ease(fast / 1.1)
        yaw = want if yaw is None else yaw
        step = _wrap(want - yaw) * min(1, 6 * dt)
        yaw += step
        turn += (step / dt - turn) * min(1, 5 * dt)
        flow += (_clamp(fast / 3, 0, 1) - flow) * min(1, 5 * dt)
        o["x"], o["y"], o["z"] = x, y, z
        breathe = math.sin(1.05 * t + c["phase"])
        if swim or sea:
            phase += dt * {"jelly": 2.2 + 3.6 * flow, "fish": 3.4 + 6 * flow, "whale": 1.6 + 2 * flow, "ray": 1.6 + 2.7 * flow}.get(g["body"], 2 + 3.6 * flow)
            o["y"] += (.014 + .012 * flow) * h * math.sin(1.25 * t + c["phase"])
            o["pitch"] = {"mermaid": 34, "jelly": 20, "human": 30}.get(g["body"], 0) * flow - _clamp(v[1] * 2.4, -22, 22) * (1 if not human else .4)
            o["roll"] = -_clamp(turn * .07, -18, 18)
            o["amp"] = (17 if g["body"] != "human" else 9) * (1 + flow)
        else:
            phase += dt * (1.05 + 7.5 * flow)
            o["amp"] = 30 * flow
            o["y"] += .035 * h * abs(math.sin(phase)) * flow + (.05 * h * abs(math.sin(phase)) * flow if g["body"] == "other" else 0)
            o["roll"] = 3 * math.sin(phase) * flow
        o["phase"] = phase
        o["sp"], o["sr"] = 1.5 * breathe, 1.6 * math.sin(.8 * t + c["phase"])
        o["hp"], o["hr"] = -.7 * o["pitch"] * human + 1.5 * math.sin(.9 * t + 1), 2 * math.sin(.7 * t + c["phase"])
        o["lid"] = max([min(1, max(0, 1 - (abs(t - b) - .03) / .09)) for b in lids if abs(t - b) < .2] + [0])
        for i, name in enumerate(acts):
            s = t - c["acts"][0] - i * part
            if 0 <= s < part:
                _gesture(name, s, part, _bell(s, 0, part), h, o)
        o["yaw"] += yaw
        if human:  # đầu và mắt hướng về người đang nhìn
            tx, ty, tz = (to[0], to[1] + friend["h"] * .7, to[2]) if to else eye if a["look_at"] == "camera" or fast < .4 else (x + v[0], y + h * .7, z + v[2])
            hy = _clamp(_wrap(math.degrees(math.atan2(tx - x, tz - z)) - yaw), -32, 32)
            hp = _clamp(-math.degrees(math.atan2(ty - y - h * .7, max(.3, math.hypot(tx - x, tz - z)))), -24, 20)
            k = 1 if f == 0 else min(1, 4.5 * dt)
            head = [head[0] + (hy - head[0]) * k, head[1] + (hp - head[1]) * k]
            o["hy"] += head[0] * .8
            o["sy"] += head[0] * .15
            o["hp"] += head[1] * .8
        c["f"] += [o[n] for n in CHANNELS]


def _camera(act, cast, frames, secs, tall) -> list[list[float]]:
    """x y z, looking at x y z, lens. The distance always follows from how big the subject should be in the picture."""
    kind, n, fov = act["camera"], act["n"], 36.0
    tv = math.tan(math.radians(fov / 2))
    th = tv * (9 / 16 if tall else 16 / 9)
    chosen = [c for c in cast if c["a"]["name"] == act["focus"]]
    if kind in ("wide", "two_shot", "reveal", "high_angle") or not chosen:
        group = chosen + [c for c in cast if c not in chosen] if kind != "two_shot" or len(cast) < 3 else (chosen + [c for c in cast if c not in chosen])[:2]
    else:
        group = chosen
    close = {"close": (.46, .74), "medium": (.72, .58), "push_in": (.66, .6), "low_angle": (.8, .56), "follow": (1.0, .52), "orbit": (.9, .52)}.get(kind, (.95, .5))
    side = -1 if n % 2 else 1
    out, mid, dist = [], None, None
    on = lambda c, p: abs(p[0]) < 5.5 * (.7 if tall else 1) and p[2] < 9
    for f in range(frames):
        t, u = f / FILM, f / max(1, frames - 1)
        ahead = min(f + 6, frames - 1)
        seen = [(c, c["path"][ahead]) for c in group if on(c, c["path"][ahead])] or [(c, [_clamp(c["path"][ahead][0], -2.4, 2.4), c["path"][ahead][1], min(6, c["path"][ahead][2])]) for c in group[:1]]
        wide = lambda c: max(.8, c["g"]["size"][0] / max(.01, c["g"]["size"][1])) * c["h"]
        left, right = min(p[0] - wide(c) / 2 for c, p in seen), max(p[0] + wide(c) / 2 for c, p in seen)
        low, top = min(p[1] for _, p in seen), max(p[1] + c["h"] for c, p in seen)
        if len(seen) == 1 and kind != "wide":
            c, p = seen[0]
            H, W = close[0] * c["h"], wide(c) * .5 if kind != "close" else 0
            W = max(W * (.8 if tall else 1), close[0] * c["h"] * .6, c["g"]["head"] * 1.3 * c["h"])
            aim = [p[0] - c["g"]["neckX"] * c["h"] * .7, p[1] + close[1] * c["h"], p[2]]  # đầu có khi lệch khỏi tâm mô hình
        else:
            H, W = (top - low) * .66, (right - left) / 2 + (-.05 if tall else .25)
            aim = [(left + right) / 2, (top + low) / 2, sum(p[2] for _, p in seen) / len(seen)]
        if kind == "wide":
            H, W, aim[1] = H + 1.0, W + (.6 if tall else 1.3), aim[1] + (.35 if tall else .7)
        d = _clamp(max(H / tv, W / th), 1.3, 22)
        if tall:
            aim[1] -= .12 * d * tv  # chừa chỗ cho phụ đề ở dưới
        m = 1 if f == 0 else 1 - math.exp(-3 / FILM)
        mid = aim if mid is None else [q + (b - q) * m for q, b in zip(mid, aim)]
        dist = d if dist is None else dist + (d - dist) * m
        s = _ease(u)
        ang, up, r = side * 13 + 9 * (u - .5), 3.5 if tall else 6.0, dist * (1.05 - .1 * s)
        if kind == "orbit":
            ang = side * (34 - 68 * s)
        elif kind == "push_in":
            r = dist * (1.5 - .75 * s)
        elif kind == "reveal":
            r, up = dist * (.62 + .75 * s), 4 + 10 * s
        elif kind == "low_angle":
            up = -5
        elif kind == "high_angle":
            up = 27 - 8 * s
        elif kind == "close":
            ang, up = side * 9 + 4 * (u - .5), 3
        elif kind == "follow":
            ang = side * 22 + 10 * (u - .5)
        ang += .35 * math.sin(.9 * t + n)
        a, e = math.radians(ang), math.radians(up + .3 * math.sin(1.1 * t))
        pos = [mid[0] + r * math.sin(a) * math.cos(e), max(.3, mid[1] + r * math.sin(e)), mid[2] - r * math.cos(a) * math.cos(e)]
        out.append([*pos, *mid, fov])
    return out
