"""Which project the AI is working on, and stopping it there."""
import time

from app import activity, ai, config, db, engine, project
from test_review import web  # noqa: F401


def test_activity_per_project(world, web, monkeypatch):
    db.run("DELETE FROM jobs"); a, b = project.create("A", "x"), project.create("B", "y"); cid = project.get(a)["channel_id"]
    vid = db.insert("videos", project_id=a, channel_id=cid, title="Phim A", angle="", format="short", status="scripted")
    seen = []
    def job(ref):
        activity.say("Ghép cảnh 1/2"); seen.append(web.get("/api/state").json()["activity"])
        assert web.post(f"/api/projects/{a}/status/paused").status_code == 200
        seen.append(activity.public()); activity.say("Ghép cảnh 2/2"); seen.append("không dừng")
    monkeypatch.setitem(engine.JOBS, "render", job)
    db.enqueue("render", vid); engine.execute(engine.claim(True))
    n = seen[0]["now"]; assert len(n) == 1 and n[0]["project"] == a and n[0]["about"] == "Phim A" and n[0]["step"] == "Ghép cảnh 1/2" and seen[0]["projects"][str(b)]["now"] == []
    assert seen[1]["now"][0]["stopping"] and len(seen) == 2 and not activity.live
    j = db.one("SELECT * FROM jobs WHERE kind='render'"); assert j["status"] == "queued" and j["attempts"] == 0
    assert engine.claim(True) is None and activity.public()["projects"][a]["waiting"] == 1  # dự án dừng thì việc nằm chờ
    db.run("DELETE FROM jobs WHERE kind!='render'"); db.enqueue("project_plan", b); assert engine.claim(False)["ref"] == b  # dự án khác vẫn chạy
    project.set_status(a, "active"); assert engine.claim(True)["ref"] == vid


def test_stuck_and_waiting(world, web):
    db.run("DELETE FROM jobs"); a = project.create("A", "x"); cid = project.get(a)["channel_id"]
    db.enqueue("project_plan", a); db.run("UPDATE jobs SET status='failed', error='Hỏng', attempts=3")
    v = db.insert("videos", project_id=a, channel_id=cid, title="V", angle="", format="short", status="held", error="Giữ")
    w = db.insert("videos", project_id=a, channel_id=cid, title="W", angle="", format="short", status="ready"); config.put("require_approval", True)
    p = web.get("/api/state").json()["activity"]["projects"][str(a)]
    assert [x["why"] for x in p["stuck"]] == ["Hỏng", "Giữ"] and p["stuck"][1]["video"] == v and p["you"][0]["video"] == w
    assert web.post(f"/api/jobs/{p['stuck'][0]['job']}/retry").status_code == 200 and activity.public()["projects"][a]["waiting"] >= 1
    assert web.post(f"/api/jobs/{p['stuck'][0]['job']}/retry").status_code == 400 and web.post("/api/jobs/1/x").status_code == 404


def test_retry_a_step_from_the_card(world, web):
    from app import phases
    p = project.create("A", "x"); f = phases.add_phase(p, "Một"); s = phases.add_step(p, f, "ai", "Tìm hiểu"); phases.start_phase(p, f)
    db.update("steps", s, status="failed"); config.put("paused", True)
    j = db.insert("jobs", kind="project_step", ref=s, status="failed", run_at=0, error="Hỏng", updated=time.time())
    x = activity.public()["projects"][p]["stuck"][0]; assert x["job"] == j and x["auto"]
    activity.retry(j); assert db.one("SELECT status s FROM steps WHERE id=?", s)["s"] == "running"


def test_says_what_a_project_waits_for(world, monkeypatch):
    from app import acting
    config.put("ai_provider", "openai"); db.run("DELETE FROM jobs"); p = project.create("A", "x")
    h = lambda: activity.public()["projects"][p]["hold"]
    assert h() is None
    db.insert("videos", project_id=p, channel_id=None, title="V", angle="", format="short", status="planned", publish_at=time.time() + 9 * 86400)
    assert h() is None  # còn việc thì làm tiếp, không đợi gần ngày đăng
    a = [db.insert("videos", project_id=p, channel_id=None, title=f"R{i}", angle="", format="short", status="ready", publish_at=time.time() + (i + 1) * 86400) for i in range(5)]
    config.put("require_approval", True); assert "5 video, chờ bạn duyệt" in h()["text"] and "Còn 1 video" in h()["text"]
    config.put("require_approval", False); assert "'R0' đăng trước" in h()["text"] and h()["at"] < time.time() + 86401
    for i in a: db.update("videos", i, status="published")
    monkeypatch.setattr(acting, "style", lambda p: "story_wait"); monkeypatch.setattr(acting, "can_act", lambda: True)
    assert "nối thư mục" in h()["text"]
    f = db.insert("folders", project_id=p, path="/x"); [db.run("INSERT INTO files(project_id,folder_id,rel,kind,state,size,mtime,created) VALUES(?,?,?,'model',?,1,1,1)", p, f, r, s) for r, s in (("a.fbx", "seen"), ("b.fbx", "done"))]
    assert "1/2" in h()["text"] and h()["at"] is None
    config.put("cap_ai_calls", 0); assert "bạn đặt" in h()["text"] and h()["at"] > time.time()
