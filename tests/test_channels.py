"""Every channel runs its own campaign."""
import json, sqlite3, time

from fastapi.testclient import TestClient

from app import config, db, engine, main, studio
from test_all import brain, connect, drain  # noqa: F401


def client():
    c = TestClient(main.app, base_url="http://localhost"); c.headers["X-YouTool"] = "1"
    return c


def test_each_channel_has_its_own_plan(world, brain):
    a, b = connect("a"), connect("b", "en")
    with client() as c:
        c.post("/api/login", json={"password": "mat-khau-thu-1"})
        for ch, topic, per, hour in ((a, "bếp", 3, 9), (b, "space", 7, 20)):
            assert c.post(f"/api/settings?channel={ch}", json={"niche": topic, "videos_per_week": per, "publish_hour": hour, "languages": [["vi", "en"][ch == b]]}).status_code == 200
            assert c.post(f"/api/goals?channel={ch}", json={"text": "mục tiêu " + topic, "metric": "subscribers", "target": 100}).status_code == 200
        assert c.post("/api/goals?channel=99", json={"text": "x"}).status_code == 400
        drain()
        sa, sb = (c.get(f"/api/state?channel={x}").json() for x in (a, b))
        assert (sa["settings"]["niche"], sb["settings"]["niche"]) == ("bếp", "space") and config.get("niche") == ""
        assert [g["text"] for g in sb["goals"]] == ["mục tiêu space"] and sa["campaign"]["id"] != sb["campaign"]["id"]
        assert brain.count("chiến lược") == 2 and brain.count("ý tưởng") == 2
        assert sa["videos"] and sb["videos"] and not {v["id"] for v in sa["videos"]} & {v["id"] for v in sb["videos"]}
        # cùng tới giờ đăng: mỗi kênh đăng video của mình, đúng ngôn ngữ
        db.run("UPDATE videos SET publish_at=? WHERE format='short' OR id IN(SELECT MIN(id) FROM videos GROUP BY channel_id)", time.time() - 1)
        drain()
        got = {v["who"]: v["snippet"]["defaultAudioLanguage"] for v in world["videos"].values()}
        assert got == {"a": "vi", "b": "en"} and len(world["videos"]) == 2
        # lập lại chiến lược cho một kênh không đụng kênh kia
        before = engine.campaign(engine.channel(a))["id"]
        c.post(f"/api/run/strategy?channel={b}", json={}); drain()
        assert engine.campaign(engine.channel(a))["id"] == before and engine.campaign(engine.channel(b))["id"] != sb["campaign"]["id"]
        engine.job_stats(0); engine.job_report(a); engine.job_report(b)
        rs = db.q("SELECT * FROM reports ORDER BY channel_id")
        assert [json.loads(r["facts"])["kenh"] for r in rs] == ["Kênh a", "Kênh b"] and json.loads(rs[1]["facts"])["tong_dang_ky"] == 7
        # chuyển b thành kênh đăng bản dịch của a
        assert c.post(f"/api/channels/{a}", json={"language": "vi", "follows": a}).status_code == 400
        assert c.post(f"/api/channels/{b}", json={"language": "en", "follows": a}).status_code == 200
        assert engine.cfg(engine.channel(a), "languages") == ["vi", "en"] and [o["id"] for o in engine.owners()] == [a]
        assert c.post(f"/api/channels/{a}", json={"language": "vi", "follows": b}).status_code == 400
        c.post(f"/api/channels/{b}", json={"language": "en"})
        # ngắt a: việc của a dừng, b không bị đụng
        n = len(engine.goals(engine.channel(b)))
        assert c.delete(f"/api/channels/{a}").status_code == 200
        assert not db.one("SELECT 1 FROM videos WHERE channel_id=? AND status IN('planned','scripted','ready')", a) and len(engine.goals(engine.channel(b))) == n
        c.delete(f"/api/channels/{b}")  # kênh cuối: kế hoạch chờ kênh kết nối sau
        assert engine.goals(None) and engine.campaign(None)
        k = connect("moi"); engine.tick(); assert engine.goals(engine.channel(k)) and engine.campaign(engine.channel(k))


def test_old_database_is_upgraded(world, tmp_path):
    old = tmp_path / "cu"; old.mkdir()
    c = sqlite3.connect(old / "youtool.db")
    c.executescript("""CREATE TABLE channels(id INTEGER PRIMARY KEY, yt_id TEXT UNIQUE NOT NULL, title TEXT NOT NULL, language TEXT NOT NULL DEFAULT '', is_main INTEGER NOT NULL DEFAULT 0, token TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ok', created REAL NOT NULL);
    CREATE TABLE goals(id INTEGER PRIMARY KEY, text TEXT NOT NULL, metric TEXT NOT NULL DEFAULT '', target REAL, deadline TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active', created REAL NOT NULL);
    CREATE TABLE campaigns(id INTEGER PRIMARY KEY, name TEXT NOT NULL, strategy TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', created REAL NOT NULL);
    CREATE TABLE videos(id INTEGER PRIMARY KEY, campaign_id INTEGER, title TEXT NOT NULL, angle TEXT NOT NULL DEFAULT '', format TEXT NOT NULL DEFAULT 'long', status TEXT NOT NULL DEFAULT 'planned', script TEXT, qa TEXT, error TEXT NOT NULL DEFAULT '', publish_at REAL, demo INTEGER NOT NULL DEFAULT 0, approved INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
    CREATE TABLE reports(day TEXT PRIMARY KEY, body TEXT NOT NULL, facts TEXT NOT NULL, created REAL NOT NULL);
    INSERT INTO channels VALUES(1,'UC1','Một','vi',1,'chrome:p1','ok',1),(2,'UC2','Hai','en',0,'chrome:p1','ok',1);
    INSERT INTO goals(text,created) VALUES('g',1); INSERT INTO campaigns(name,strategy,created) VALUES('c','{}',1); INSERT INTO videos(title,created) VALUES('v',1);
    INSERT INTO reports VALUES('2026-12-30','cũ','{}',1);""")
    c.close()
    db.DATA = old
    engine.adopt()
    assert [x["follows"] for x in db.q("SELECT follows FROM channels ORDER BY id")] == [None, 1]
    assert {db.one(f"SELECT channel_id c FROM {t}")["c"] for t in ("goals", "campaigns", "videos", "reports")} == {1}
    assert db.one("SELECT body FROM reports")["body"] == "cũ" and studio.profile_of(1) == "p1"
