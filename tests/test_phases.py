"""Kế hoạch theo phase, kiến thức và khung chat riêng của từng dự án."""
import json
import sqlite3
import time

from app import activity, ai, chat, config, db, engine, phases, project
from app.demo import answer
from app.schemas import Plan
from test_all import brain, small  # noqa: F401
from test_chat import act, say  # noqa: F401
from test_review import web  # noqa: F401
from test_projects import connect


def steps(pid):
    return [(s["title"], s["status"]) for f in phases.public(pid) for s in f["steps"]]


def test_plan_runs_phase_by_phase(world, monkeypatch):
    a = connect("UCa", "SMEW")
    config.put("ai_provider", "openai")
    p = project.create("Game", "Xếp hình")
    d = engine.desk(a, p)
    seen = []
    monkeypatch.setattr(ai, "ask", lambda schema, system, prompt, note: seen.append(prompt) or answer(schema, prompt))
    phases.save_note(p, "Cách chơi", "Ghép ba viên cùng màu")
    assert phases.make(d, "Ra mắt tháng 3") == 2 and "Ra mắt tháng 3" in seen[0] and "Ghép ba viên" in seen[0]
    engine.tick(); engine.tick()
    f1, f2 = phases.public(p)
    assert (f1["status"], f2["status"]) == ("running", "todo") and not db.q("SELECT 1 FROM videos")  # video chờ bước nghiên cứu trước nó
    ai_step, pick, _ = f1["steps"]
    assert not any(s["you"] for s in f1["steps"]) and ai_step["status"] == "running" and len(db.q("SELECT 1 FROM jobs WHERE kind='project_step'")) == 1
    assert not any("mục tiêu" in t["text"] for t in engine.todos())
    engine.job_project_step(ai_step["id"])
    assert [(n["source"], n["title"]) for n in phases.notes(p)] == [("user", "Cách chơi"), ("ai", "Tìm hiểu người chơi")]
    engine.tick(); engine.job_project_step(pick["id"])
    engine.tick(); engine.tick()
    v = db.one("SELECT * FROM videos")
    assert (v["title"], v["format"], v["project_id"], len(db.q("SELECT 1 FROM videos"))) == ("Game này chơi thế nào?", "short", p, 1)
    assert "Kết quả mẫu" in engine.script_prompt(v) and phases.public(p)[0]["steps"][2]["now"] == "Đã lên lịch"
    db.update("videos", v["id"], status="published")
    engine.tick()
    f1, f2 = phases.public(p)
    assert (f1["status"], f2["status"]) == ("done", "running") and len(db.q("SELECT 1 FROM videos")) == 3
    # bỏ bước thì hủy video; bỏ phase giữ video đã viết kịch bản
    s1, s2 = f2["steps"]
    phases.drop_step(p, s1["id"])
    assert db.one("SELECT status s FROM videos WHERE id=?", s1["video_id"])["s"] == "cancelled"
    db.update("videos", s2["video_id"], status="scripted")
    phases.drop_phase(p, f2["id"])
    assert db.one("SELECT status s FROM videos WHERE id=?", s2["video_id"])["s"] == "scripted" and not phases.has_open(p)


def test_failed_step_and_bounds(world, monkeypatch):
    connect("UCa", "SMEW")
    config.put("ai_provider", "openai")
    p, other = project.create("Game"), project.create("Khác")
    f = phases.add_phase(p, "Một")
    s = phases.add_step(p, f, "ai", "Tìm hiểu")
    phases.add_step(p, f, "video", "Video sau")
    monkeypatch.setattr(ai, "ask", lambda *a: 1 / 0)
    engine.tick()
    db.run("UPDATE jobs SET attempts=3 WHERE kind='project_step'")
    engine.execute(db.one("SELECT * FROM jobs WHERE kind='project_step'"))
    engine.tick()
    assert steps(p) == [("Tìm hiểu", "failed"), ("Video sau", "running")]
    db.run("UPDATE jobs SET updated=updated-? WHERE kind='project_step'", activity.AGAIN + 60)
    engine.tick()  # tự thử lại, không cần ai bấm
    assert steps(p)[0][1] == "running" and db.one("SELECT tries t FROM steps WHERE id=?", s)["t"] == 1
    db.update("steps", s, status="failed"); db.run("DELETE FROM jobs WHERE kind='project_step'")
    phases.retry_step(p, s)
    assert steps(p)[0][1] == "running" and db.one("SELECT 1 FROM jobs WHERE kind='project_step' AND status='queued'")
    for bad in (lambda: phases.drop_step(other, s), lambda: phases.add_phase(p, " "), lambda: phases.add_step(other, f, "ai", "x"), lambda: phases.add_step(p, f, "khac", "x"),
                lambda: phases.save_note(p, "x", "y" * 20001), lambda: phases.save_note(other, "x", "y", phases.save_note(p, "a", "b")), lambda: phases.replace(p, Plan(phases=[]))):
        try:
            bad()
        except ValueError:
            continue
        raise AssertionError(bad)
    project.set_status(p, "closed")
    assert not phases.has_open(p) and not db.q("SELECT 1 FROM jobs WHERE kind='project_step' AND status='queued'")


def test_project_chat(say, web, monkeypatch):
    config.put("paused", True)
    cid = engine.key(engine.channel())
    p = project.create("Game", "Xếp hình", channel=cid)
    fixed = ai._call
    monkeypatch.setattr(ai, "_call", lambda pr, sy, prompt, schema, note: answer(Plan, "").model_dump_json() if note == "kế hoạch dự án" else fixed(pr, sy, prompt, schema, note))

    def go(text, *turns):
        say.turns(turns)
        assert web.post(f"/api/chat?project={p}", json={"text": text}).status_code == 200
        return wait()

    def wait():
        for _ in range(200):
            m = web.get(f"/api/chat?project={p}").json()[-1]
            if m["state"] != "working" and not any(a["state"] == "running" for a in m["actions"]):
                return m
            time.sleep(.05)

    m = go("lên kế hoạch", ("Đang lập", act("plan", text="ra mắt")), ("Xong", ))
    assert m["actions"][0]["state"] == "done" and "2 phase" in m["actions"][0]["result"] and len(phases.public(p)) == 2
    assert "Xếp hình" in say.prompts[0] and "Chọn tư liệu cho video" in say.prompts[1]  # kế hoạch mới có trong lượt sau
    assert web.get("/api/chat").json() == []  # chat chung của kênh tách riêng
    fid = phases.public(p)[1]["id"]
    m = go("x", ("a", act("step_add", id=fid, title="Thêm", key="video", format="short"), act("note_save", title="Giá", text="Miễn phí"),
                 act("video_add", title="Riêng", format="short"), act("goal_add", text="1.000 lượt tải")), ("b",))
    assert [a["state"] for a in m["actions"]] == ["done"] * 4, m
    assert db.one("SELECT project_id p FROM videos")["p"] == p and db.one("SELECT project_id p FROM goals")["p"] == p and phases.notes(p)[0]["text"] == "Miễn phí"
    m = go("làm lại kế hoạch", ("a", act("plan", text="mới")), ("Xong",))  # làm ngay, không hỏi lại
    assert m["actions"][0]["state"] == "done" and len(phases.public(p)[-1]["steps"]) == 2
    # lệnh của dự án không dùng được ở chat chung
    say.turns([("a", act("phase_add", title="x")), ("b",)])
    web.post("/api/chat", json={"text": "x"})
    for _ in range(100):
        m = web.get("/api/chat").json()[-1]
        if m["state"] != "working":
            break
        time.sleep(.05)
    assert m["actions"][0]["state"] == "failed"


def test_interrupted_and_old_chat(world, tmp_path, monkeypatch):
    connect("UCa", "A")
    db.run("INSERT INTO chat(ts,role,text,actions) VALUES(1,'ai','x',?)", json.dumps([{"do": "plan", "label": "L", "state": "running", "result": ""}]))
    chat.recover()
    assert json.loads(db.one("SELECT actions FROM chat")["actions"])[0]["state"] == "failed"
    old = tmp_path / "cu"
    old.mkdir()
    c = sqlite3.connect(old / "youtool.db")
    c.executescript(db.SCHEMA.replace("state TEXT NOT NULL DEFAULT '', project_id INTEGER);", "state TEXT NOT NULL DEFAULT '');"))
    c.execute("INSERT INTO chat(ts,role,text) VALUES(1,'user','cũ')")
    c.commit()
    c.close()
    monkeypatch.setattr(db, "DATA", old)
    assert db.one("SELECT text,project_id FROM chat") == {"text": "cũ", "project_id": None}


def test_old_plans_and_broken_videos(world):
    """Steps once left to the owner go to the AI, and broken work is tried again until it is given up."""
    connect("UCa", "SMEW"); config.put("ai_provider", "openai")
    p = project.create("Game"); cid = project.get(p)["channel_id"]
    f = phases.add_phase(p, "Một"); s = phases.add_step(p, f, "ai", "Duyệt lời thoại")
    db.run("UPDATE steps SET kind='user' WHERE id=?", s); db.run("UPDATE phases SET status='done' WHERE id=?", f)
    phases.adopt(); engine.tick()
    assert steps(p) == [("Duyệt lời thoại", "running")] and phases.public(p)[0]["steps"][0]["kind"] == "ai" and db.one("SELECT 1 FROM jobs WHERE kind='project_step'")
    new = lambda st, **k: db.insert("videos", project_id=p, channel_id=cid, title=st, angle="", format="short", status=st, publish_at=time.time() + 9e6, **k)
    bad, held, half = new("failed", script="{}"), new("held", script="{}"), new("held", script="{}")
    for v, url in ((half, "studio:abc"), (dull := new("held", script="{}"), None)):
        db.run("INSERT INTO outputs(video_id,language,kind,status,title,upload_url) VALUES(?,'vi','main','ready','x',?)", v, url)
    st = lambda v: db.one("SELECT status s FROM videos WHERE id=?", v)["s"]
    activity.revive(time.time())
    assert (st(bad), st(held), st(half), st(dull)) == ("scripted", "planned", "held", "scripted") and {j["kind"] for j in db.q("SELECT kind FROM jobs WHERE ref IN(?,?)", bad, held)} >= {"render", "script"}
    db.run("UPDATE videos SET status='held', tries=3 WHERE id=?", held)
    activity.revive(time.time() + activity.AGAIN + 60)
    assert st(held) == "cancelled" and st(half) == "held"
    a = activity.public()["projects"][p]
    assert [(x["video"], x["auto"]) for x in a["stuck"]] == [(half, None)] and not a["you"]
