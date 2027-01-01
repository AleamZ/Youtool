"""The owner's review screen, the setup page and the database upgrade."""
import json, sqlite3

import pytest
from fastapi.testclient import TestClient

from conftest import Fake  # noqa: F401
from app import ai, config, db, engine, main, tools
from test_all import brain, connect, drain, make_ready  # noqa: F401


@pytest.fixture
def web(world):
    c = TestClient(main.web, headers={"X-YouTool": "1"})
    main.fails.clear()
    assert c.post("/api/login", json={"password": "mat-khau-thu-1"}).status_code == 200
    return c


def test_edit_before_posting(world, brain, web):
    connect("main", "vi"); config.put("require_approval", True)
    vid = make_ready("short", ("vi",))
    v = web.get(f"/api/video/{vid}").json()
    s, f = v["script"]["main"], v["files"]["vi"]
    assert v["editable"] and f["thumbs"] == [1, 2, 3] and len({web.get(f"/files/{f['id']}/thumb?n={n}").content for n in (1, 2, 3)}) == 3
    said, work = len(world["tts"]), engine.workdir(vid, "vi")
    before = {p.name: p.stat().st_mtime_ns for p in work.glob("s*.mkv")}

    # Tiêu đề, ảnh bìa, giờ đăng: lưu ngay, không dựng lại
    old = web.get(f"/files/{f['id']}/thumb?n=3").content
    r = web.put(f"/api/video/{vid}", json={"language": "vi", "title": "Tiêu đề của tôi", "thumb": 3, "thumbnail_text": "CHỮ MỚI", "publish_at": "2030-01-02T03:04"})
    assert r.json() == {"rendering": False}, r.text
    o = db.one("SELECT * FROM outputs WHERE video_id=?", vid)
    assert o["title"] == "Tiêu đề của tôi" and o["thumb_path"].endswith("thumb-3.jpg") and web.get(f"/files/{f['id']}/thumb").content != old
    assert web.get(f"/api/video/{vid}").json()["gio_dang"] == "2030-01-02T03:04" and db.one("SELECT status s FROM videos WHERE id=?", vid)["s"] == "ready"

    # Sửa lời một cảnh: chỉ cảnh đó đọc và dựng lại, cần duyệt lại, giữ ảnh bìa đã chọn
    db.update("videos", vid, approved=1)
    scenes = [{} for _ in s["scenes"]]; scenes[1] = {"narration": "Lời mới do chủ kênh viết."}
    assert web.put(f"/api/video/{vid}", json={"scenes": scenes}).json() == {"rendering": True}
    assert not db.one("SELECT 1 FROM outputs WHERE video_id=?", vid)
    drain()
    got = db.one("SELECT status,approved FROM videos WHERE id=?", vid)
    after = {p.name: p.stat().st_mtime_ns for p in work.glob("s*.mkv")}
    assert got == {"status": "ready", "approved": 0} and len(world["tts"]) == said + 1 and world["tts"][-1][1]["text"] == "Lời mới do chủ kênh viết."
    assert [k for k in before if before[k] != after[k]] == ["s01.mkv"]
    o = db.one("SELECT * FROM outputs WHERE video_id=?", vid)
    assert o["title"] == "Tiêu đề của tôi" and o["thumb_path"].endswith("thumb-3.jpg") and not world["videos"]

    # Dữ liệu sai hoặc video đang đăng: từ chối và không đổi gì
    for bad in ({"title": " "}, {"thumb": 9}, {"scenes": [{}]}, {"scenes": [{"narration": ""}] + [{} for _ in scenes[1:]]}, {"language": "fr"}):
        assert web.put(f"/api/video/{vid}", json=bad).status_code == 400, bad
    db.update("outputs", o["id"], upload_url="studio:")
    assert web.put(f"/api/video/{vid}", json={"title": "Muộn rồi"}).status_code == 400
    assert db.one("SELECT title FROM videos WHERE id=?", vid)["title"] == "Tiêu đề của tôi"


def test_setup_steps(world, web, monkeypatch):
    done = lambda: web.get("/api/state").json()["setup"]["done"]
    monkeypatch.setattr(tools, "have", lambda: {"ffmpeg": True, "chrome": True, "blender": False})
    assert [k for k, v in done().items() if v] == ["may"]
    config.put("elevenlabs_key", "k1"); assert not done()["giong"]
    assert "3 giọng" in web.post("/api/voices/test").json()["text"] and done()["giong"]
    config.put("elevenlabs_key", "k2"); assert not done()["giong"]  # khóa mới phải kiểm tra lại
    config.put("ai_provider", "claude_agent"); monkeypatch.setattr(ai, "test", lambda: "tốt")
    web.post("/api/ai/test"); assert done()["ai"]
    config.put("ai_provider", "codex"); assert not done()["ai"]
    assert web.post("/api/settings", json={"mode_chosen": True, "require_approval": True, "paused": False}).status_code == 200 and done()["dang"]
    for path in ("/api/tools/rm", "/api/tools/ffmpeg", "/api/ai/login/bash", "/api/ai/login/claude"):  # không phải Windows, hoặc không có trong danh sách
        assert web.post(path).status_code == 400, path
    assert web.get("/api/ai/login/bash").status_code == 400 and web.post("/api/tools/check").status_code == 200


def test_old_database_upgrades(world, tmp_path, monkeypatch):
    p = tmp_path / "old"; p.mkdir()
    c = sqlite3.connect(p / "youtool.db")
    new = ",\n  impressions INTEGER, ctr REAL,"
    i = db.SCHEMA.index(new); j = db.SCHEMA.index("  PRIMARY KEY(day, scope, ref));", i)
    c.executescript(db.SCHEMA[:i] + ",\n" + db.SCHEMA[j:])
    c.execute("INSERT INTO channels(yt_id,title,token,created) VALUES('UCx','X','chrome:p1',1)")
    c.execute("INSERT INTO stats(day,scope,ref,views) VALUES('2026-12-31','channel','UCx',5)"); c.commit(); c.close()
    monkeypatch.setattr(db, "DATA", p)
    assert db.one("SELECT views,ctr,source FROM stats") == {"views": 5, "ctr": None, "source": "studio"}


def test_trying_again_is_not_approving(world):
    """"Thử lại" on a video nobody could watch yet must not let it be posted unseen."""
    config.put("require_approval", True)
    mk = lambda st, out: (i := db.insert("videos", title="V", angle="", format="short", status=st, script="{}", publish_at=1)) and (out and db.run("INSERT INTO outputs(video_id,language,kind) VALUES(?,'vi','main')", i), i)[1]
    ok = lambda i: db.one("SELECT status,approved FROM videos WHERE id=?", i)
    a, b, c, d = mk("failed", False), mk("held", False), mk("failed", True), mk("ready", True)
    for i in (a, b, c, d): engine.resume_video(i)
    assert ok(a) == ok(b) == {"status": "scripted", "approved": 0} and ok(c)["approved"] == 0 and ok(d) == {"status": "ready", "approved": 1}
