"""Dự án: kế hoạch riêng cho từng sản phẩm, chung hoặc khác kênh, và video dùng tư liệu thật."""
import io
import json
import sqlite3
import subprocess
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import ai, config, db, engine, gen, main, media, project, youtube
from app.demo import answer
from app.schemas import Ideas, Review, Script, Strategy

H = {"X-YouTool": "1"}


def connect(yt, title, lang="vi"):
    youtube.register(yt, title, "token-" + yt)
    cid = db.one("SELECT id FROM channels WHERE yt_id=?", yt)["id"]
    db.update("channels", cid, language=lang)
    engine.adopt()
    return cid


def png(size=(640, 360), color=(200, 40, 40), mode="RGB"):
    b = io.BytesIO()
    Image.new(mode, size, color).save(b, "PNG")
    return b.getvalue()


@pytest.fixture
def web(world, monkeypatch):
    config.set_password("mat-khau-thu-1")
    with TestClient(main.app, base_url="http://localhost") as c:
        monkeypatch.setattr(engine, "kick", lambda: None)
        assert c.post("/api/login", json={"password": "mat-khau-thu-1"}, headers=H).status_code == 200
        c.headers.update(H)
        yield c


def test_shared_channel(web):
    a = connect("UCa", "SMEW")
    db.insert("goals", channel_id=a, text="Mục tiêu chung")
    one = web.post("/api/projects", json={"name": "Game Một", "brief": "Game xếp hình", "links": "https://store.example.com/1", "goal": "1.000 lượt tải"}).json()["id"]
    two = web.post("/api/projects", json={"name": "Game Hai", "goal": "Ra mắt", "per_week": 7}).json()["id"]
    assert web.post("/api/projects", json={"name": "game một"}).status_code == 400 and web.post("/api/projects", json={"name": "x", "links": "javascript:alert(1)"}).status_code == 400
    d0, d1, d2 = engine.desk(a), engine.desk(a, one), engine.desk(a, two)
    assert [len(engine.goals(d)) for d in (d0, d1, d2)] == [1, 1, 1] and len(engine.goals(engine.everything(d0))) == 3
    config.put("niche", "khoa học"); config.put("forbidden", "chính trị")
    web.post(f"/api/settings?project={one}", json={"forbidden": "spoil", "publish_hour": 21})
    assert engine.cfg(d1, "niche") == "" and engine.cfg(d1, "publish_hour") == 19
    d1 = engine.desk(pid=one)
    assert engine.cfg(d1, "forbidden") == "chính trị\nspoil" and engine.cfg(d1, "publish_hour") == 21 and engine.cfg(d0, "publish_hour") == 19
    assert web.post(f"/api/settings?project={one}", json={"languages": ["en"]}).status_code == 400
    # chiến dịch của dự án này không đụng tới dự án khác hay nội dung chung
    s = answer(Strategy, "")
    c0, c1 = engine.set_strategy(s, False, d0), engine.set_strategy(s, False, d1)
    v0, v1 = engine.add_video("A", "", "long", False, d0), engine.add_video("B", "", "long", False, d1)
    assert engine.campaign(d0)["id"] == c0 and engine.campaign(d1)["id"] == c1 and not engine.campaign(d2)
    engine.set_strategy(s, False, d1)
    st = lambda v: db.one("SELECT status s FROM videos WHERE id=?", v)["s"]
    assert (st(v0), st(v1)) == ("planned", "cancelled") and [j["kind"] for j in db.q("SELECT kind FROM jobs")] == ["channel_info"]
    # hai dự án chung kênh không hẹn cùng một lúc
    config.put("publish_hour", 21)
    t0, t1 = (db.one("SELECT publish_at t FROM videos WHERE id=?", engine.add_video(x, "", "long", False, engine.desk(a, p)))["t"] for x, p in (("C", two), ("D", one)))
    assert abs(t0 - t1) >= 10800
    s = web.get("/api/state").json()
    assert [p["name"] for p in s["projects"]] == ["Game Một", "Game Hai"] and s["projects"][0]["next"]["n"] == 1 and [g["text"] for g in s["goals"]] == ["Mục tiêu chung"]


def test_cycle_and_pause(world, monkeypatch):
    a = connect("UCa", "SMEW")
    config.put("ai_provider", "openai"); config.put("gates", dict.fromkeys(("strategy", "plan", "publish"), "none"))
    p = project.create("Game Một", "Xếp hình", goal="Ra mắt")
    engine.tick()
    assert [(j["kind"], j["ref"]) for j in db.q("SELECT kind,ref FROM jobs WHERE kind LIKE '%strategy'")] == [("project_strategy", p)]
    seen = []
    monkeypatch.setattr(ai, "ask", lambda schema, system, prompt, note: seen.append(prompt) or answer(schema, prompt))
    engine.job_project_strategy(p); engine.tick()
    d = engine.desk(a, p)
    assert "Xếp hình" in seen[0] and db.one("SELECT 1 FROM jobs WHERE kind='project_plan' AND ref=?", p) and not db.one("SELECT 1 FROM jobs WHERE kind='ideas'")
    engine.job_project_plan(p); engine.tick()
    for s in db.q("SELECT id FROM steps WHERE kind='ai'"):
        engine.job_project_step(s["id"]); engine.tick()
    assert "Xếp hình" in seen[1] and {v["project_id"] for v in db.q("SELECT project_id FROM videos")} == {p}
    v = db.one("SELECT id FROM videos ORDER BY id LIMIT 1")["id"]
    db.run("UPDATE videos SET status='ready', publish_at=? WHERE id=?", time.time() - 9, v)
    db.run("INSERT INTO outputs(video_id,language,kind) VALUES(?,'vi','main')", v)
    project.set_status(p, "paused")
    engine.tick()
    assert not db.one("SELECT 1 FROM jobs WHERE kind='publish'")
    project.set_status(p, "active")
    engine.tick()
    assert db.one("SELECT 1 FROM jobs WHERE kind='publish'")
    db.run("DELETE FROM jobs")
    project.set_status(p, "closed")
    assert not db.q(f"SELECT 1 FROM videos WHERE status IN {engine.LIVE}") and engine.todos()
    project.set_status(p, "active")
    assert not any("mục tiêu" in t["text"] for t in engine.todos())


def test_move_and_disconnect(web):
    a, b, e = connect("UCa", "A"), connect("UCb", "B"), connect("UCe", "E", "en")
    p = project.create("Game", goal="Ra mắt", channel=a)
    v = engine.add_video("X", "", "long", False, engine.desk(pid=p))
    body = {"name": "Game", "channel": b}
    assert web.put(f"/api/projects/{p}", json=body).status_code == 200
    assert {db.one(f"SELECT channel_id c FROM {t}")["c"] for t in ("goals", "videos", "projects")} == {b} and len(engine.goals(engine.desk(b, p))) == 1
    db.update("videos", v, script=json.dumps({"main": {}, "tr": {}}))
    assert web.put(f"/api/projects/{p}", json={**body, "channel": e}).status_code == 400
    assert web.post(f"/api/channels/{b}", json={"language": "vi", "follows": a}).status_code == 400
    assert web.delete(f"/api/channels/{b}").status_code == 200
    got = project.get(p)
    assert got["status"] == "paused" and got["channel_id"] == a and db.one("SELECT status s FROM videos WHERE id=?", v)["s"] == "cancelled" and engine.goals(engine.desk(pid=p))


def test_files_and_render(web, tmp_path, monkeypatch):
    connect("UCa", "A")
    p = project.create("Game", "Xếp hình", links="https://store.example.com/g")
    up = lambda name, data, **q: web.post(f"/api/projects/{p}/files", params={"name": name, **q}, content=data)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=10:d=30", "-pix_fmt", "yuv420p", tmp_path / "c.mp4"], check=True)
    img, clip = up("../../anh chup.png", png()).json()["id"], up("choi.mp4", (tmp_path / "c.mp4").read_bytes()).json()["id"]
    assert up("logo.png", png((300, 100), (0, 255, 0, 255), "RGBA"), logo=True).status_code == 200
    logo = up("logo2.png", png((300, 100), (0, 255, 0, 255), "RGBA"), logo=True).json()["id"]
    for bad in (("x.exe", b"MZ"), ("x.png", b"khong phai anh"), ("x.mp4", b"khong phai clip")):
        assert up(*bad).status_code == 400
    monkeypatch.setitem(project.BIG, "image", 10)
    assert up("to.png", png()).status_code == 400
    assert sorted(f.stem for f in project.folder(p).iterdir()) == sorted(map(str, (img, clip, logo)))  # không sót file tải dở, logo cũ đã xóa
    for i in (img, clip, logo):
        assert web.get(f"/api/projects/{p}/files/{i}").status_code == 200
    assert web.get(f"/api/projects/{p + 1}/files/{img}").status_code == 400
    web.put(f"/api/projects/{p}/files/{clip}", json={"note": "giây 12 đánh trùm"})

    vid = engine.add_video("X", "", "long", False, engine.desk(pid=p))
    v = db.one("SELECT * FROM videos WHERE id=?", vid)
    text = engine.script_prompt(v)
    assert "giây 12 đánh trùm" in text and "asset (" in text and "logo2" not in text
    s = answer(Script, "").model_dump()
    base = {**s["scenes"][0], "objects": [], "points": [], "bars": [], "stat": "", "visual": "asset"}
    s["scenes"] = [{**base, "video_prompt": x} for x in (str(img), f"{clip}@12", str(clip), str(clip), "999", str(logo))]
    n = engine.normalize(s, p)
    assert [x["visual"] for x in n["scenes"]] == ["asset"] * 4 + ["title"] * 2
    assert engine.normalize({"scenes": [{**base, "video_prompt": str(img)}]})["scenes"][0]["visual"] == "title"  # dự án khác hoặc không dự án
    engine.save_script(vid, n, Review(ok=True, score=90, issues=[]))
    assert "https://store.example.com/g" in db.loads(db.one("SELECT script s FROM videos WHERE id=?", vid)["s"])["main"]["description"]
    got = media.pick_assets(n, p)["scenes"]
    starts = [x["start"] for x in got[1:4]]
    assert starts[0] == 12 and len(set(starts)) == 3
    for size in ((320, 180), (180, 320)):
        for x in got[:2]:
            c = media.asset_clip(x, size, 2)
            o = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", c], capture_output=True, text=True).stdout.split()
            assert o == [f"{size[0]},{size[1]}"]
    im = media.draw({**got[0], "logo": media.logo(p)}, media.scene_state(got[0], 1, 2, []), [], (1920, 1080), "vi", media.PALETTES[0], True)
    assert im.getpixel((1920 - 60, 60)) == (0, 255, 0, 255)
    assert web.delete(f"/api/projects/{p}/files/{img}").status_code == 200 and "asset" not in media.pick_assets(n, p)["scenes"][0]


def test_old_database(world, tmp_path, monkeypatch):
    """Dữ liệu từ bản trước giữ nguyên và thuộc nội dung chung của kênh."""
    old = tmp_path / "cu"
    old.mkdir()
    c = sqlite3.connect(old / "youtool.db")
    c.executescript(db.SCHEMA.replace(", project_id INTEGER)", ")").replace(", project_id INTEGER, extra TEXT NOT NULL DEFAULT '{}')", ")"))
    c.execute("INSERT INTO channels(id,yt_id,title,token,created,is_main) VALUES(1,'UCa','A','x',1,1)")
    c.execute("INSERT INTO goals(text,created,channel_id) VALUES('Cũ',1,1)")
    c.commit()
    c.close()
    monkeypatch.setattr(db, "DATA", old)
    config.bootstrap()
    assert [g["text"] for g in engine.goals(engine.desk(1))] == ["Cũ"] and project.public() == []
