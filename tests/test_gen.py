"""Ảnh AI, Meshy và Hyper3D, thử với máy chủ giả tại chỗ. Không gọi dịch vụ thật."""
import base64
import io
import json
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from app import config, db, gen, media
from app.schemas import Scene

KEY = "khoa-thu-123"


def png(size=(96, 64)):
    b = io.BytesIO()
    Image.new("RGB", size, (200, 90, 40)).save(b, "PNG")
    return b.getvalue()


def glb():
    """Một tam giác có ảnh, đặt trong node bị dời và phóng to."""
    pos, uv, tri, tex = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0), struct.pack("<6f", 0, 0, 1, 0, 0, 1), struct.pack("<3H2x", 0, 1, 2), png((4, 4))
    blob, views = b"", []
    for x in (pos, uv, tri, tex):
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(x)})
        blob += x + b"\0" * (-len(x) % 4)
    g = {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "translation": [5, 0, 0], "scale": [2, 2, 2]}],
         "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}]}],
         "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}], "textures": [{"source": 0}], "images": [{"bufferView": 3, "mimeType": "image/png"}],
         "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}, {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC2"},
                       {"bufferView": 2, "componentType": 5123, "count": 3, "type": "SCALAR"}], "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    j = json.dumps(g).encode()
    j += b" " * (-len(j) % 4)
    return struct.pack("<4sII", b"glTF", 2, 28 + len(j) + len(blob)) + struct.pack("<I4s", len(j), b"JSON") + j + struct.pack("<I4s", len(blob), b"BIN\0") + blob


@pytest.fixture
def api(world, monkeypatch):
    seen, say = [], {"image": "sse", "meshy": ["IN_PROGRESS", "SUCCEEDED"], "hyper": ["Generating", "Done"]}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def out(self, body, kind="application/json", code=200):
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def go(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.command, self.path, self.headers.get("Authorization"), raw))
            me, b64 = f"http://127.0.0.1:{srv.server_port}", base64.b64encode(png()).decode()
            p = self.path
            if p == "/file.glb":
                return self.out(glb(), "model/gltf-binary")
            if p == "/file.png":
                return self.out(png(), "image/png")
            if self.headers.get("Authorization") != f"Bearer {KEY}":
                return self.out({"error": {"message": "bad key " + str(self.headers.get("Authorization"))}}, code=401)
            if p == "/v1/images/generations":
                if say["image"] == "json":
                    return self.out({"data": [{"url": me + "/file.png"}]})
                if say["image"] == "error":
                    return self.out(b'event: error\ndata: {"error":{"message":"het tien"}}\n\n', "text/event-stream")
                return self.out((f': ping\n\nevent: image_generation.partial_image\ndata: {json.dumps({"type": "image_generation.partial_image", "b64_json": "AAAAAAAAAAAA"})}\n\n'
                                 f'event: image_generation.completed\ndata: {json.dumps({"type": "image_generation.completed", "b64_json": b64})}\n\ndata: [DONE]\n\n').encode(), "text/event-stream")
            if p == "/openapi/v2/text-to-3d":
                return self.out({"id": "m1", "result": "m1"}, code=202)
            if p == "/openapi/v2/tasks/m1":
                st = say["meshy"].pop(0) if len(say["meshy"]) > 1 else say["meshy"][0]
                return self.out({"status": st, "output": {"model_urls": {"glb": me + "/file.glb"}}, "task_error": {"message": "xau"}})
            if p == "/api/v2/rodin":
                return self.out({"uuid": "h1", "jobs": {"subscription_key": "s1"}}, code=201)
            if p == "/api/v2/status":
                return self.out({"jobs": [{"status": say["hyper"].pop(0) if len(say["hyper"]) > 1 else say["hyper"][0]}]})
            if p == "/api/v2/download":
                return self.out({"list": [{"name": "preview.webp", "url": me + "/x"}, {"name": "base.glb", "url": me + "/file.glb"}]})
            self.out({"balance": 42})
        do_GET = do_POST = go
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    me = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(gen, "MESHY", me)
    monkeypatch.setattr(gen, "HYPER", me)
    monkeypatch.setenv("YOUTOOL_POLL", "0")
    for k, v in dict(image_url=me + "/v1", image_key=KEY, image_model="anh-1", use_ai_image=True, meshy_key=KEY, hyper3d_key=KEY).items():
        config.put(k, v)
    yield seen, say
    srv.shutdown()


def test_image(api):
    seen, say = api
    a = gen.image("a cat", False)
    assert Image.open(a).size == (96, 64)  # bản hoàn chỉnh, không phải bản xem trước
    body = json.loads(seen[0][3])
    assert body["model"] == "anh-1" and body["size"] == "1536x1024" and not body["watermark"]
    assert gen.image("a cat", False) == a and len(seen) == 1  # không trả tiền hai lần
    say["image"] = "json"
    gen.image("a dog", True)
    assert seen[-1][1] == "/file.png" and seen[-1][2] is None  # key không đi tới nơi chứa ảnh
    say["image"] = "error"
    with pytest.raises(gen.GenError, match="het tien"):
        gen.image("a cow", True)
    config.put("image_key", "sai-key-999")
    with pytest.raises(gen.GenError) as e:
        gen.image("a pig", True)
    assert "API key không đúng" in str(e.value) and "sai-key-999" not in str(e.value)
    config.put("cap_ai_images", 2)
    with pytest.raises(gen.GenError, match="hạn mức"):
        gen.image("a hen", True)


@pytest.mark.parametrize("who", ["meshy", "hyper3d"])
def test_model(api, who):
    seen, say = api
    config.put("model3d_by", who)
    say["meshy" if who == "meshy" else "hyper"][-1] = "FAILED" if who == "meshy" else "Failed"
    with pytest.raises(gen.Lost):
        gen.model("a brass telescope")
    say.update(meshy=["IN_PROGRESS", "SUCCEEDED"], hyper=["Generating", "Done"])
    f = gen.model("a brass telescope")
    orders = [s for s in seen if s[1] in ("/openapi/v2/text-to-3d", "/api/v2/rodin")]
    assert len(orders) == 2 and b"brass telescope" in orders[0][3]
    assert gen.model("a brass telescope") == f and len([s for s in seen if s[1] == orders[0][1]]) == 2
    f.unlink()  # máy tắt giữa chừng: phiếu còn đó thì lấy tiếp, không đặt mới
    f.with_suffix(".json").write_text(json.dumps({"id": "m1" if who == "meshy" else "h1", "sub": "s1"}))
    config.put("cap_ai_models", 0)
    assert gen.model("a brass telescope").exists() and len([s for s in seen if s[1] == orders[0][1]]) == 2
    with pytest.raises(gen.GenError, match="hạn mức"):
        gen.model("a chair")
    assert "42" in gen.check(who)


def test_unpack(world, tmp_path):
    (tmp_path / "a.glb").write_bytes(glb())
    gen.unpack(tmp_path / "a.glb", tmp_path / "a.bin")
    b = (tmp_path / "a.bin").read_bytes()
    assert struct.unpack_from("<ii9f", b) == pytest.approx((1, 9, .5, 0, 0, -.5, 0, 0, .5, 1, 0))  # lật x, đứng trên sàn, cao 1
    at = 8 + 36
    assert struct.unpack_from("<i", b, at)[0] == 0
    assert struct.unpack_from("<i6f", b, at + 4) == (6, 0, 1, 1, 1, 0, 0)
    assert struct.unpack_from("<i3i", b, at + 32) == (3, 0, 2, 1)
    assert b.endswith(png((4, 4)))
    with pytest.raises(gen.GenError):
        gen.parts(b"glTF" + b"\0" * 40)


def scene(kind):
    return Scene(narration="Một câu.", heading="Mèo", visual=kind, points=[], stat="", bars=[], objects=[], video_prompt="a cat").model_dump()


def test_scenes(api, monkeypatch):
    seen, say = api
    pal, size = media.PALETTES[0], (320, 180)
    clip = media.image_clip(scene("ai_image"), size)
    assert 19 < media.voice.duration(clip) < 21
    config.put("model3d_by", "meshy")
    s = media.order_models({"scenes": [scene("model3d"), scene("title")]})["scenes"]
    assert s[0]["glb"].exists() and media.is_3d(s[0]) and not media.is_3d(s[1])
    spec = media.unity_shot(s[0], size, pal)
    assert spec["model"] == s[0]["glb"].name and not spec["objects"]
    got = []
    monkeypatch.setattr(media.unity, "render", lambda clips, **k: got.extend(clips) or (_ for _ in ()).throw(media.unity.UnityError("giả")))
    with pytest.raises(media.unity.UnityError):
        media.unity_clips([spec])
    assert got[0]["mesh"].endswith(".bin") and (db.DATA / "models" / (s[0]["glb"].stem + ".bin")).exists()
    config.put("cap_ai_models", 0)  # hết hạn mức: cảnh trở thành cảnh chữ, video vẫn dựng được
    assert "glb" not in media.order_models({"scenes": [{**scene("model3d"), "video_prompt": "khác"}]})["scenes"][0]
