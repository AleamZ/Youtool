"""Pictures from an OpenAI-style image service, and 3D models from Meshy or Hyper3D. Paid results are kept and never ordered twice."""
import base64
import hashlib
import io
import json
import os
import struct
import time
from pathlib import Path

import httpx
from PIL import Image

from . import accounts, ai, config, db

MESHY = os.environ.get("YOUTOOL_MESHY_API", "https://api.meshy.ai")
HYPER = os.environ.get("YOUTOOL_HYPER3D_API", "https://api.hyper3d.com")
BIG = 200 * 1024 * 1024
FILM_FACES = 120000  # nhân vật đóng phim; chi tiết nhỏ hơn nữa nằm trong ảnh bề mặt
FACES = 50000  # đủ nét cho video, không làm đầy bộ nhớ card đồ họa


class GenError(Exception):
    pass


def _file(folder: str, ext: str, *parts) -> Path:
    p = db.DATA / folder
    p.mkdir(parents=True, exist_ok=True)
    return p / (hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:20] + ext)


def _why(r: httpx.Response, name: str) -> GenError:
    """The service's own words, without ever echoing the key it was sent."""
    try:
        d = r.json()
        d = d.get("error") or d.get("message") or d.get("detail") or d
        text = str(d.get("message") or d if isinstance(d, dict) else d)
    except ValueError:
        text = r.text
    hint = {401: "API key không đúng", 403: "API key không có quyền", 402: "hết tiền trong tài khoản", 404: "sai địa chỉ hoặc model", 429: "đang bị giới hạn, thử lại sau"}.get(r.status_code, "")
    key = r.request.headers.get("Authorization", "").removeprefix("Bearer ")
    return GenError(f"{name} trả lỗi {r.status_code}" + (f" ({hint})" if hint else "") + ": " + (text.replace(key, "***") if key else text)[:200])


def _cap(kind: str, cap: str, what: str) -> None:
    if ai.used(kind)["n"] >= config.get(cap):
        raise GenError(f"Hết hạn mức {what} trong ngày")


# ---- ảnh --------------------------------------------------------------------
def _picture(d):
    """Find the picture wherever this kind of service puts it: {data:[{b64_json|url}]}, {b64_json}, {url}, {result}..."""
    if isinstance(d, list):
        return next((x for i in d if (x := _picture(i))), None)
    if not isinstance(d, dict):
        return None
    for k in ("b64_json", "result", "image", "url", "image_url"):
        if isinstance(v := d.get(k), str) and len(v) > 8:
            return v
    return next((x for k in ("data", "images", "image", "output", "result", "response", "item") if (x := _picture(d.get(k)))), None)


def _events(lines):
    """(name, data) of each server-sent event."""
    name, data = "", []
    for ln in lines:
        if not ln.strip():
            if data:
                yield name, "\n".join(data)
            name, data = "", []
        elif ln.startswith("event:"):
            name = ln[6:].strip()
        elif ln.startswith("data:"):
            data.append(ln[5:].strip())
    if data:
        yield name, "\n".join(data)


def _ask_image(prompt: str, size: str) -> bytes:
    base, key, model = config.get("image_url").rstrip("/"), config.get("image_key"), config.get("image_model")
    if not (base and key and model):
        raise GenError("Chưa nhập đủ địa chỉ, model và key của ảnh AI")
    url = base if base.endswith("/generations") else base + "/images/generations"
    body = {"model": model, "prompt": prompt, "n": 1, "size": size, "quality": "auto", "background": "auto", "output_format": "png"}
    if "api.openai.com" in base:
        body["stream"] = True
    else:
        body |= {"image_detail": "high", "watermark": False, "prompt_extend": True}
    found = None
    with httpx.stream("POST", url, json=body, headers={"Authorization": f"Bearer {key}", "Accept": "text/event-stream"}, timeout=httpx.Timeout(600, connect=30)) as r:
        if r.status_code >= 400:
            r.read()
            raise _why(r, "Dịch vụ ảnh")
        if r.headers.get("content-type", "").startswith("image/"):
            return r.read()
        if "event-stream" in r.headers.get("content-type", ""):
            for name, data in _events(r.iter_lines()):
                try:
                    d = json.loads(data)
                except ValueError:
                    continue  # [DONE] và dòng giữ kết nối
                kind = name + " " + str(d.get("type", "") if isinstance(d, dict) else "")
                if "partial" in kind:
                    continue
                if isinstance(d, dict) and d.get("error") or "error" in kind or "failed" in kind:
                    e = d.get("error") or d if isinstance(d, dict) else d
                    raise GenError("Dịch vụ ảnh báo lỗi: " + str(e.get("message") or e if isinstance(e, dict) else e).replace(key, "***")[:200])
                found = _picture(d) or found
        else:
            r.read()
            try:
                found = _picture(r.json())
            except ValueError:
                raise GenError("Dịch vụ ảnh trả về nội dung lạ. Hãy kiểm tra địa chỉ, thường kết thúc bằng /v1") from None
    if not found:
        raise GenError("Dịch vụ ảnh không trả về ảnh nào")
    if found.startswith(("http://", "https://")):
        r = httpx.get(found, timeout=120, follow_redirects=True)  # không gửi key tới nơi chứa ảnh
        if r.status_code >= 400:
            raise GenError(f"Không tải được ảnh vừa tạo ({r.status_code})")
        return r.content
    return base64.b64decode(found.split(",", 1)[-1])


def image(prompt: str, tall: bool, again: bool = False) -> Path:
    size = "1024x1536" if tall else "1536x1024"
    out = _file("images", ".png", config.get("image_model"), prompt, size)
    if out.exists() and not again:
        return out
    _cap("image", "cap_ai_images", "ảnh AI")

    def order():
        raw = _ask_image(prompt, size)
        ai.record("image", 1, 0, config.get("image_model"))
        return raw
    raw = accounts.run("image_key", order)
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        raise GenError("Dịch vụ ảnh trả về file không phải ảnh") from None
    tmp = out.with_suffix(".part")
    im.save(tmp, "PNG")
    tmp.replace(out)
    return out


# ---- mô hình 3D -------------------------------------------------------------
def provider() -> str:
    """Which 3D service is chosen and has a key, or ''."""
    p = config.get("model3d_by")
    return p if p != "none" and config.get(p + "_key") else ""


def _call(method, url, key, name, **kw) -> dict:
    r = httpx.request(method, url, headers={"Authorization": f"Bearer {key}"}, timeout=120, **kw)
    if r.status_code >= 400:
        raise _why(r, name)
    d = r.json()
    if isinstance(d, dict) and d.get("error"):  # Hyper3D báo lỗi kèm mã 201
        raise GenError(f"{name} báo lỗi: {d['error']} {d.get('message') or ''}"[:250])
    return d


def _meshy_start(key, prompt) -> dict:
    model = config.get("meshy_model")
    body = {"prompt": prompt[:800], "ai_model": model, "should_texture": True, "texture_model": "meshy-7", "target_formats": ["glb"]}
    if "-t" not in model and "topology" not in model:
        body |= {"should_remesh": True, "topology": "triangle", "target_polycount": FACES}
    d = _call("POST", f"{MESHY}/openapi/v2/text-to-3d", key, "Meshy", json=body)
    return {"id": d.get("id") or d["result"]}


def _meshy_poll(key, t) -> str | None:
    d = _call("GET", f"{MESHY}/openapi/v2/tasks/{t['id']}", key, "Meshy")
    if d["status"] in ("FAILED", "CANCELED", "EXPIRED"):
        raise Lost("Meshy không tạo được mô hình: " + str((d.get("task_error") or {}).get("message") or d["status"])[:200])
    return d["output"]["model_urls"]["glb"] if d["status"] == "SUCCEEDED" else None


def _hyper_start(key, prompt) -> dict:
    form = {"prompt": prompt[:1024], "tier": config.get("hyper3d_model"), "mesh_mode": "Raw", "quality_override": str(FACES), "geometry_file_format": "glb", "material": "PBR"}
    d = _call("POST", f"{HYPER}/api/v2/rodin", key, "Hyper3D", files={k: (None, v) for k, v in form.items()})
    return {"id": d["uuid"], "sub": d["jobs"]["subscription_key"]}


def _hyper_poll(key, t) -> str | None:
    st = [j["status"] for j in _call("POST", f"{HYPER}/api/v2/status", key, "Hyper3D", json={"subscription_key": t["sub"]})["jobs"]]
    if "Failed" in st:
        raise Lost("Hyper3D không tạo được mô hình")
    if not st or any(s != "Done" for s in st):
        return None
    files = _call("POST", f"{HYPER}/api/v2/download", key, "Hyper3D", json={"task_uuid": t["id"]})["list"]
    return next((f["url"] for f in files if f["name"].lower().endswith(".glb")), None)


class Lost(GenError):
    """The order itself failed, so the next try may place a new one."""


SERVICES = {"meshy": (_meshy_start, _meshy_poll), "hyper3d": (_hyper_start, _hyper_poll)}


def model(prompt: str) -> Path:
    """A textured GLB. The order is written down first, so a restart waits for it instead of paying again."""
    p = provider()
    if not p:
        raise GenError("Chưa chọn Meshy hoặc Hyper3D, hoặc chưa nhập key")
    out = _file("models", ".glb", p, config.get(p + "_model"), prompt)
    if out.exists():
        return out
    start, poll = SERVICES[p]
    ticket = out.with_suffix(".json")
    if not ticket.exists():
        _cap("model3d", "cap_ai_models", "mô hình 3D")

        def order():
            t = start(config.get(p + "_key"), prompt)
            ticket.write_text(json.dumps({**t, "acc": accounts.current()}), encoding="utf-8")
            ai.record("model3d", 1, 0, p)
        accounts.run(p + "_key", order)
    t, url = json.loads(ticket.read_text(encoding="utf-8")), None
    with accounts.using(accounts.of(t.get("acc"))):  # hỏi lại đúng tài khoản đã đặt
        key = config.get(p + "_key")
    for _ in range(180):
        try:
            url = poll(key, t)
        except Lost:
            ticket.unlink()
            raise
        if url:
            break
        time.sleep(float(os.environ.get("YOUTOOL_POLL", "8")))
    if not url:
        raise GenError("Mô hình 3D chưa xong sau 24 phút, lần sau sẽ lấy tiếp")
    _fetch(url, out)
    ticket.unlink()
    return out


def _fetch(url, out):
    tmp, n = out.with_suffix(".part"), 0
    with httpx.stream("GET", url, timeout=300, follow_redirects=True) as r, open(tmp, "wb") as f:
        r.raise_for_status()
        for b in r.iter_bytes():
            n += len(b)
            if n > BIG:
                raise GenError("Mô hình 3D quá lớn")
            f.write(b)
    parts(tmp.read_bytes())  # file hỏng thì báo ngay, không để tới lúc dựng
    tmp.replace(out)


def _film_file(tag) -> Path:
    return _file("models", ".glb", "phim", tag)


def ordered(tag) -> bool:
    out = _film_file(tag)
    return out.exists() or out.with_suffix(".json").exists()


def film(tag: str, pics: list[bytes] = ()) -> Path | None:
    """A detailed character from straight-on pictures, front first. None while Meshy is still working on it."""
    out = _film_file(tag)
    ticket = out.with_suffix(".json")
    if out.exists():
        return out
    if not ticket.exists():
        model = config.get("meshy_model")
        body = {"image_urls": ["data:image/png;base64," + base64.b64encode(p).decode() for p in pics], "ai_model": model if model in ("latest", "meshy-7.5", "meshy-7.1") else "latest",
                "geometry_resolution": "2k", "should_remesh": True, "topology": "triangle", "target_polycount": FILM_FACES,
                "should_texture": True, "texture_model": "meshy-7", "enable_pbr": True, "texture_resolution": "4k", "target_formats": ["glb"]}

        def order():
            d = _call("POST", f"{MESHY}/openapi/v2/multi-image-to-3d", config.get("meshy_key"), "Meshy", json=body)
            ticket.write_text(json.dumps({"id": d.get("id") or d["result"], "acc": accounts.current()}), encoding="utf-8")
            ai.record("model3d", 1, 0, "meshy (bản đẹp)")
        accounts.run("meshy_key", order)
        return None
    t = json.loads(ticket.read_text(encoding="utf-8"))
    with accounts.using(accounts.of(t.get("acc"))):
        key = config.get("meshy_key")
    try:
        url = _meshy_poll(key, t)
    except Lost:
        ticket.unlink()
        raise
    if url:
        _fetch(url, out)
        ticket.unlink()
    return out if url else None


def check(what: str) -> str:
    """Ask a 3D service how much credit is left: proves the key works and costs nothing."""
    name, url = {"meshy": ("Meshy", f"{MESHY}/openapi/v1/balance"), "hyper3d": ("Hyper3D", f"{HYPER}/api/v2/check_balance")}[what]
    if not (key := config.get(what + "_key")):
        raise GenError(f"Chưa nhập key của {name}")
    d = _call("GET", url, key, name)
    left = d.get("balance", (d.get("data") or {}).get("balance") if isinstance(d.get("data"), dict) else None)
    return f"{name} nhận key" + (f", còn {left} credit" if left is not None else "")


# ---- đọc file GLB cho Unity --------------------------------------------------
_TYPE = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
_WIDE = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _mul(a, b):  # ma trận 4x4 xếp theo cột như glTF
    return [sum(a[k * 4 + r] * b[c * 4 + k] for k in range(4)) for c in range(4) for r in range(4)]


def _local(n):
    if "matrix" in n:
        return n["matrix"]
    (x, y, z, w), s, t = n.get("rotation", (0, 0, 0, 1)), n.get("scale", (1, 1, 1)), n.get("translation", (0, 0, 0))
    return [(1 - 2 * (y * y + z * z)) * s[0], 2 * (x * y + z * w) * s[0], 2 * (x * z - y * w) * s[0], 0,
            2 * (x * y - z * w) * s[1], (1 - 2 * (x * x + z * z)) * s[1], 2 * (y * z + x * w) * s[1], 0,
            2 * (x * z + y * w) * s[2], 2 * (y * z - x * w) * s[2], (1 - 2 * (x * x + y * y)) * s[2], 0, *t, 1]


def parts(glb: bytes) -> list[dict]:
    """Every mesh of a GLB in world space: positions, normals, uv, triangles, colour and base texture."""
    try:
        magic, _, _ = struct.unpack_from("<4sII", glb)
        n, kind = struct.unpack_from("<I4s", glb, 12)
        if magic != b"glTF" or kind != b"JSON":
            raise ValueError
        g, blob = json.loads(glb[20:20 + n]), glb[20 + n + 8:]
        if bad := set(g.get("extensionsRequired", [])) & {"KHR_draco_mesh_compression", "EXT_meshopt_compression"}:
            raise GenError(f"Mô hình 3D dùng kiểu nén chưa đọc được: {', '.join(bad)}")

        def read(i):
            a = g["accessors"][i]
            v, c, w = g["bufferViews"][a["bufferView"]], _TYPE[a["componentType"]], _WIDE[a["type"]]
            at, size = v.get("byteOffset", 0) + a.get("byteOffset", 0), struct.calcsize(c) * w
            step = v.get("byteStride") or size
            if step == size:
                flat = struct.unpack_from(f"<{a['count'] * w}{c}", blob, at)
            else:
                flat = [x for k in range(a["count"]) for x in struct.unpack_from(f"<{w}{c}", blob, at + k * step)]
            if a.get("normalized"):
                top = {"b": 127, "B": 255, "h": 32767, "H": 65535}[c]
                flat = [x / top for x in flat]
            return flat

        out = []

        def walk(i, up):
            node = g["nodes"][i]
            m = _mul(up, _local(node))
            for pr in g["meshes"][node["mesh"]]["primitives"] if "mesh" in node else []:
                at = pr["attributes"]
                if pr.get("mode", 4) != 4:
                    continue
                p, nr = read(at["POSITION"]), read(at["NORMAL"]) if "NORMAL" in at else []
                pos = [m[r] * p[k] + m[4 + r] * p[k + 1] + m[8 + r] * p[k + 2] + m[12 + r] for k in range(0, len(p), 3) for r in range(3)]
                nor = [m[r] * nr[k] + m[4 + r] * nr[k + 1] + m[8 + r] * nr[k + 2] for k in range(0, len(nr), 3) for r in range(3)]
                whole = g["materials"][pr["material"]] if "material" in pr else {}
                mat = whole.get("pbrMetallicRoughness", {})

                def picture(t):
                    if not t:
                        return b""
                    src = g["textures"][t["index"]]
                    im = g["images"][src.get("source", src.get("extensions", {}).get("EXT_texture_webp", {}).get("source", 0))]
                    v = g["bufferViews"][im["bufferView"]]
                    return blob[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]]
                tex = picture(mat.get("baseColorTexture"))
                out.append({"pos": pos, "nor": nor, "uv": list(read(at["TEXCOORD_0"])) if "TEXCOORD_0" in at else [], "masks": [list(read(at[f"TEXCOORD_{i}"]))[::2] if f"TEXCOORD_{i}" in at else [] for i in (1, 2, 3)],
                            "tri": list(read(pr["indices"])) if "indices" in pr else list(range(len(pos) // 3)), "color": mat.get("baseColorFactor", [1, 1, 1, 1]), "tex": tex,
                            "bump": picture(whole.get("normalTexture")), "rough": picture(mat.get("metallicRoughnessTexture"))})
            for c in node.get("children", []):
                walk(c, m)
        for r in g["scenes"][g.get("scene", 0)]["nodes"]:
            walk(r, [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
    except (struct.error, ValueError, KeyError, IndexError, TypeError) as e:
        raise GenError(f"Không đọc được file mô hình 3D ({type(e).__name__})") from None
    if not any(p["tri"] for p in out):
        raise GenError("File mô hình 3D không có hình")
    return out


def _bump(normal: bytes, rough: bytes) -> bytes:
    """Fine relief and shininess in one picture: RGB is the surface's direction, alpha is its roughness."""
    if not normal:
        return b""
    im = Image.open(io.BytesIO(normal)).convert("RGB")
    dull = Image.open(io.BytesIO(rough)).convert("RGB").getchannel("G").resize(im.size) if rough else Image.new("L", im.size, 200)
    im.putalpha(dull)
    b = io.BytesIO()
    im.save(b, "PNG", compress_level=1)
    return b.getvalue()


def unpack(glb: Path, dest: Path, rig=False) -> None:
    """Rewrite a GLB as the plain list of numbers that YouToolRender.cs reads, in Unity's left-handed axes, sized to stand on a floor."""
    ps = parts(glb.read_bytes())
    lo, hi = [min(min(p["pos"][k::3]) for p in ps if p["pos"]) for k in range(3)], [max(max(p["pos"][k::3]) for p in ps if p["pos"]) for k in range(3)]
    mid = [(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2]
    s = 1 / max(hi[1] - lo[1], (hi[0] - lo[0]) * .8, (hi[2] - lo[2]) * .8, 1e-9)
    with open(dest, "wb") as f:
        f.write(struct.pack("<i", len(ps)))
        for p in ps:
            n = len(p["pos"]) // 3
            q = [(v - mid[i % 3]) * s * (-1 if i % 3 == 0 else 1) for i, v in enumerate(p["pos"])]
            nor = [-v if i % 3 == 0 else v for i, v in enumerate(p["nor"])]
            uv = [1 - v if i % 2 else v for i, v in enumerate(p["uv"])]
            tri = [x for k in range(0, len(p["tri"]) - 2, 3) for x in (p["tri"][k], p["tri"][k + 2], p["tri"][k + 1])]  # đổi chiều tam giác vì trục x bị lật
            tex = p["tex"]
            if tex and not tex.startswith((b"\x89PNG", b"\xff\xd8")):  # Unity chỉ đọc PNG và JPG
                b = io.BytesIO()
                Image.open(io.BytesIO(tex)).convert("RGB").save(b, "PNG")
                tex = b.getvalue()
            for a, c in ((q, "f"), (nor, "f"), (uv, "f"), (tri, "i")):
                f.write(struct.pack(f"<i{len(a)}{c}", len(a), *a))
            for a in p["masks"] if rig else []:  # tua, tóc, tay: chỉ nhân vật diễn mới có
                f.write(struct.pack(f"<i{len(a)}f", len(a), *a))
            f.write(struct.pack("<4fi", *p["color"][:4], len(tex)) + tex)
            if rig:
                bump = _bump(p["bump"], p["rough"])
                f.write(struct.pack("<i", len(bump)) + bump)
            assert n
