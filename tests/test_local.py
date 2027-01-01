"""A linked folder on this computer: what is read, what is refused, and how the game's models reach a video."""
import json, re, shutil, subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import ai, chat, config, db, engine, local, main, media, project

KEY = "sk-abcdefghijklmnop1234"


@pytest.fixture
def game(world, tmp_path, monkeypatch):
    """A small Unity game with a duplicate source folder, secrets and things nobody should read."""
    db.DATA = tmp_path / "data"; db.DATA.mkdir(); config.bootstrap(); config.put("paused", False)
    g = tmp_path / "pearl"
    def put(rel, t="x"): p = g / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(t, encoding="utf-8"); return p
    put("Docs/LoiChoi.md", f"Người chơi nuôi nàng tiên cá Gaya.\napi_key = {KEY}\nDự định: bán gói VIP")
    put("Docs/do-dac.txt", "1 2 3"); put("Assets/Scripts/Heroes.cs", 'new Hero("GayaMermaid","Nàng tiên cá đánh đàn")'); put("Assets/Scripts/Move.cs")
    put(".env", KEY); put("Backend/conf.json", KEY); put("Library/a.json"); put("google-services.json", KEY); put("prod-credentials.json", KEY)
    (g / "Shots").mkdir(); (g / "Tex").mkdir()
    for n, c in (("man1", "teal"), ("man2", "navy")): Image.new("RGB", (1280, 720), c).save(g / f"Shots/{n}.png")
    Image.new("RGB", (900, 400), "gold").save(g / "Shots/ten-game.png"); Image.new("RGB", (512, 512)).save(g / "Tex/wall_normal.png")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:d=4", str(g / "Shots/choi.mp4")], check=True)
    config.put("ai_provider", "anthropic")
    seen = []
    def call(provider, system, prompt, schema, note, images=()):
        seen.append((note, prompt, [Image.open(p).size for p in images])); ai.record("ai", 1, 0, note)
        if note == "chọn file để đọc":
            no = lambda w: [int(m[1]) for m in re.finditer(r'"(\d+): ([^"]*)"', prompt) if w in m[2]]
            return json.dumps({"docs": no("LoiChoi"), "code": no("Heroes.cs"), "image_dirs": no("Shots ("), "clips": no("choi.mp4"), "model_dirs": no("mô hình, ví dụ")})
        if note == "đọc tài liệu":
            return json.dumps({"notes": [{"file": int(i), "text": "Gaya là nàng tiên cá"} for i in re.findall(r'"file": (\d+)', prompt)]})
        return json.dumps({"items": [{"n": int(n), "name": "Tên " + w, "what": "Trông như " + w, "use": 0 if "man2" in w else 4, **({"right": "huy" in w, "role": "prop"} if "3D" in note else {}), "logo": "ten-game" in w} for n, w in re.findall(r"^(\d+): .*?([\w-]+)\.\w+(?: \(.*)?$", prompt, re.M)]})
    monkeypatch.setattr(ai, "_call", call)
    return g, project.create("Pearl", "Game nuôi tiên cá"), seen


def drain():
    while j := engine.claim(False):
        engine.JOBS[j["kind"]](j["ref"]); db.run("UPDATE jobs SET status='done' WHERE id=?", j["id"])


def test_read_folder(game, monkeypatch):
    g, pid, seen = game
    monkeypatch.setattr(shutil, "which", lambda x, w=shutil.which: None if x == "blender" else w(x))
    fid = local.add(pid, str(g)); drain(); local.tick(); drain()
    rels = {x["rel"] for x in db.q("SELECT rel FROM files")}
    assert "Docs/LoiChoi.md" in rels and not [r for r in rels if re.search("env|Backend|Library|google|credentials", r)]
    assert KEY not in json.dumps(seen) and "đã che" in "".join(p for _, p, _ in seen)
    k = db.q("SELECT title,source FROM notes ORDER BY title"); assert [x["source"] for x in k] == ["file", "file"] and "LoiChoi.md" in k[1]["title"]
    a = {x["name"]: x for x in db.q("SELECT * FROM assets")}
    assert set(a) == {"man1.png", "ten-game.png", "choi.mp4"} and a["ten-game.png"]["kind"] == "logo" and "man1" in a["man1.png"]["note"]
    assert all((g / "Shots" / n).exists() for n in a)  # bản gốc không bị đụng tới
    d = engine.product(project.get(pid)); assert d["thu_muc_tren_may"] and any(n["tu"] == "tài liệu nội bộ" for n in d["kien_thuc"])
    calls = len(seen); local.rescan(pid, fid); drain(); local.tick(); drain(); assert len(seen) == calls  # không có gì mới thì không hỏi AI
    Image.new("RGB", (1280, 720), "red").save(g / "Shots/man3.png"); Image.new("RGB", (1400, 720), "red").save(g / "Shots/man1.png")
    local.rescan(pid, fid); drain(); local.tick(); drain()
    b = {x["name"]: x for x in db.q("SELECT * FROM assets")}
    assert "man3.png" in b and b["man1.png"]["id"] == a["man1.png"]["id"] and b["man1.png"]["width"] == 1400 and len(seen) == calls + 1
    project.remove(pid, b["man1.png"]["id"]); Image.new("RGB", (1300, 720)).save(g / "Shots/man1.png"); local.rescan(pid, fid); drain(); local.tick(); drain()
    assert not db.one("SELECT 1 FROM assets WHERE name='man1.png'")  # chủ kênh đã xóa thì không tự thêm lại
    local.unlink(pid, fid); assert not db.q("SELECT 1 FROM files") and (g / "Docs/LoiChoi.md").exists() and db.q("SELECT 1 FROM notes")


def test_limits(game, tmp_path, monkeypatch):
    g, pid, seen = game
    for bad in ("/", str(Path.home()), str(db.DATA), str(tmp_path), "/etc", "pearl", "\\\\server\\x", str(g / "khong-co")):
        with pytest.raises(ValueError): local.add(pid, bad)
    (tmp_path / "ngoai.md").write_text("bí mật"); (g / "Docs/lien-ket.md").symlink_to(tmp_path / "ngoai.md")
    fid = local.add(pid, str(g)); drain()
    with pytest.raises(ValueError, match="đã có"): local.add(pid, str(g / "Docs"))
    assert not db.one("SELECT 1 FROM files WHERE rel LIKE '%lien-ket%'")
    x = db.one("SELECT * FROM files WHERE rel='Docs/LoiChoi.md'")
    (g / "Docs/LoiChoi.md").unlink(); (g / "Docs/LoiChoi.md").symlink_to(tmp_path / "ngoai.md")
    with pytest.raises(ValueError): local.read(pid, x["id"])
    other = project.create("Khác")
    with pytest.raises(ValueError): local.read(other, x["id"])
    config.put("cap_ai_calls", 2); seen.clear(); ai.record("ai", 1, 0, "x"); local.tick(); assert not local.room() and "mai đọc tiếp" in local.public(pid)[0]["now"]


def test_search_and_chat(game):
    g, pid, seen = game
    local.add(pid, str(g)); drain()
    r = local.search(pid, "tien ca"); assert {"Docs/LoiChoi.md", "Assets/Scripts/Heroes.cs"} <= {x["file"] for x in r} and any("đánh đàn" in s for x in r for s in x.get("dong_khop", []))
    i = next(x["so"] for x in r if x["file"].endswith(".md")); t = local.read(pid, i); assert "Gaya" in t["noi_dung"] and KEY not in t["noi_dung"]
    d = engine.desk(pid=pid); base = dict(id=0, title="", text="", key="", value="", format="")
    assert "LoiChoi" in chat.perform({**base, "do": "file_find", "text": "Gaya"}, d) and "Gaya" in chat.perform({**base, "do": "file_read", "id": i}, d)
    assert chat._risky({**base, "do": "folder_add", "value": "D:\\x"})


def test_text_kinds(tmp_path):
    import zipfile
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    with zipfile.ZipFile(tmp_path / "a.docx", "w") as z: z.writestr("word/document.xml", f"<w:document {w}><w:p><w:r><w:t>Xin </w:t><w:t>chào</w:t></w:r></w:p></w:document>")
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(tmp_path / "a.xlsx", "w") as z:
        z.writestr("xl/sharedStrings.xml", f"<sst {s}><si><t>Gaya</t></si></sst>"); z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {s}><sheetData><row><c t="s"><v>0</v></c><c><v>7</v></c></row></sheetData></worksheet>')
    assert local.text(tmp_path / "a.docx") == "Xin chào" and local.text(tmp_path / "a.xlsx") == "Gaya | 7"
    for t in (f'"token": "{KEY}"', "password = hunter2hunter2", "Authorization: Bearer abcd1234efgh", "AIzaSyA1234567890abcdefghijk"): assert "đã che" in local.clean(t) and "1234" not in local.clean(t)
    assert local.clean("Người chơi có 3 token mỗi ngày, mật khẩu là gì?") == "Người chơi có 3 token mỗi ngày, mật khẩu là gì?"


MAKE = """
import bpy, sys
d = sys.argv[-1]
def new(f):
    bpy.ops.wm.read_factory_settings(use_empty=True); f(); 
def out(n): bpy.ops.export_scene.fbx(filepath=d + '/' + n, colors_type='SRGB')
def mat(n):
    m = bpy.data.materials.new(n); m.use_nodes = True; bpy.context.object.data.materials.append(m)
new(lambda: bpy.ops.mesh.primitive_monkey_add()); out('Heroes/GayaMermaid.fbx'); out('Src/GayaMermaid.fbx')
new(lambda: bpy.ops.mesh.primitive_cube_add()); mat('MAT_Gold'); out('Kit/Wall.fbx')
new(lambda: bpy.ops.mesh.primitive_uv_sphere_add())
me = bpy.context.object.data; c = me.color_attributes.new(name='Col', type='BYTE_COLOR', domain='CORNER')
for x in c.data: x.color = (1, 0, 0, 1)
while me.uv_layers: me.uv_layers.remove(me.uv_layers[0])
out('BauVat/huy_v3.fbx')
new(lambda: bpy.ops.object.empty_add()); out('Heroes/ChiXuong.fbx')
"""


@pytest.mark.skipif(not shutil.which("blender"), reason="cần Blender")
def test_models(game, tmp_path):
    g, pid, seen = game
    A = g / "Assets/Resources"
    for d in ("Heroes", "Kit", "BauVat", "Src"): (A / d).mkdir(parents=True)
    (tmp_path / "make.py").write_text(MAKE)
    subprocess.run(["blender", "-b", "--factory-startup", "-P", str(tmp_path / "make.py"), "--", str(A)], capture_output=True, check=True)
    (g / "ArtSource").mkdir(); (A / "Src/GayaMermaid.fbx").rename(g / "ArtSource/GayaMermaid.fbx"); (A / "Src").rmdir()
    Image.new("RGB", (64, 64), (0, 200, 0)).save(A / "Heroes/GayaMermaid.png"); (A / "Kit/Hong.fbx").write_bytes(b"khong phai fbx")
    (A / "Kit/Wall.fbx.meta").write_text("  externalObjects:\n  - first:\n      type: UnityEngine:Material\n      assembly: UnityEngine.CoreModule\n      name: MAT_Gold\n    second: {fileID: 2100000, guid: " + "a" * 32 + ", type: 2}\n")
    (A / "Kit/Gold.mat").write_text("    m_Colors:\n    - _BaseColor: {r: 0.1, g: 0.1, b: 1, a: 1}\n"); (A / "Kit/Gold.mat.meta").write_text("guid: " + "a" * 32)
    local.add(pid, str(g)); drain(); local.tick(); drain()
    m = {x["rel"].split("/")[-1]: x for x in db.q("SELECT * FROM files WHERE kind='model' ORDER BY rel DESC") if x["state"] != "skip"}
    assert {k: x["state"] for k, x in m.items()} == {"GayaMermaid.fbx": "done", "Wall.fbx": "done", "huy_v3.fbx": "done", "ChiXuong.fbx": "error", "Hong.fbx": "error"}
    assert m["GayaMermaid.fbx"]["rel"].startswith("Assets/") and m["GayaMermaid.fbx"]["name"] == "Tên GayaMermaid" and "chuyển động" in m["ChiXuong.fbx"]["what"]
    assert m["huy_v3.fbx"]["turn"] == 180 and m["Wall.fbx"]["turn"] == 0
    def mid(n): return Image.open(local._shot(pid, m[n]["id"])).convert("RGB").getpixel((160, 170))
    for n, ch in (("GayaMermaid.fbx", 1), ("Wall.fbx", 2), ("huy_v3.fbx", 0)): c = mid(n); assert c[ch] == max(c) > 1.5 * sorted(c)[1], (n, c)
    assert not db.one("SELECT 1 FROM files WHERE kind='image' AND state='done' AND rel LIKE '%Gaya%'")  # ảnh bọc mô hình không thành tư liệu
    with TestClient(main.app) as c:
        c.headers["X-YouTool"] = "1"; assert c.get("/api/dirs").status_code == 401
        c.post("/api/login", json={"password": "mat-khau-thu-1"})
        assert any(x["name"] == "Docs" for x in c.get("/api/dirs", params={"path": str(g)}).json()["dirs"])
        i = m["huy_v3.fbx"]["id"]; assert c.get(f"/api/projects/{pid}/models/{i}").headers["content-type"] == "image/jpeg"
        assert c.put(f"/api/projects/{pid}/models/{i}", json={"name": "Huy hiệu đỏ", "what": "Huy hiệu"}).status_code == 200
        assert c.get(f"/api/projects/{pid}/models", params={"q": "huy hieu"}).json()["total"] == 1
        assert c.get("/api/state").json()["projects"][0]["folders"][0]["named"] == 3
    # vào kịch bản và cảnh 3D
    its = engine.product(project.get(pid), "huy hiệu đỏ")["mo_hinh_3d_trong_san_pham"]; assert {"so": f"m{i}", "ten": "Huy hiệu đỏ", "la_gi": "Huy hiệu"} in its
    sc = [{"visual": "asset", "video_prompt": p} for p in (f"m{i}", "m99999")]
    s = engine.normalize({"scenes": sc}, pid); assert [x["visual"] for x in s["scenes"]] == ["asset", "title"]
    from app import gen
    for n, ch in (("huy_v3.fbx", 0), ("GayaMermaid.fbx", 1)):
        x = media.order_models(media.pick_assets({"scenes": [{"visual": "asset", "video_prompt": f"m{m[n]['id']}"}]}, pid))["scenes"][0]
        assert x["visual"] == "model3d" and media.is_3d(x)
        p = gen.parts(x["glb"].read_bytes()); import io
        t = Image.open(io.BytesIO(p[0]["tex"])).convert("RGB"); hist = max(t.getcolors(1 << 24))[1]
        assert p[0]["uv"] and any(c[ch] > 150 and sorted(c)[1] < 80 for _, c in t.getcolors(1 << 24)), hist
        gen.unpack(x["glb"], x["glb"].with_suffix(".bin"))
