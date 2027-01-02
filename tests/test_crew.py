"""The studio team: one job per role, skills per role, and who signs what."""
import json, time

import pytest
from fastapi.testclient import TestClient

from app import ai, chat, config, crew, db, engine, main, phases, project, schemas
from test_all import brain, connect, drain, make_ready, small  # noqa: F401


@pytest.fixture
def lead(brain, monkeypatch):
    """Like the fake brain, but the Lead's words can be set per matter and every prompt is kept."""
    say, seen, was = {}, [], ai._call
    def call(provider, system, prompt, schema, note, images=()):
        seen.append((note, system, prompt, config.get("anthropic_model"), len(images)))
        for k, v in say.items():
            if note.startswith(k):
                if isinstance(v, Exception): raise v
                return json.dumps({"ok": True, "reason": "ổn", "fix": "", "ceo": False, "drop": [], **v} if schema is schemas.Verdict else v)
        return was(provider, system, prompt, schema, note, images)
    monkeypatch.setattr(ai, "_call", call)
    config.put("gates", {})
    return say, seen


@pytest.fixture
def web(world):
    with TestClient(main.app, base_url="http://localhost") as c:
        c.headers["X-YouTool"] = "1"; c.post("/api/login", json={"password": "mat-khau-thu-1"})
        yield c


def status(vid): return db.one("SELECT * FROM videos WHERE id=?", vid)


def test_every_ai_call_has_one_owner():
    for n in ("chiến lược", "ý tưởng", "kế hoạch dự án", "nghiên cứu", "kịch bản", "sửa kịch bản", "cốt truyện", "truyện 3D", "duyệt nội dung", "đọc thử truyện", "bản địa hóa", "báo cáo ngày", "chat", "chỉnh dựng video", "đóng gói", "Lead duyệt kịch bản"):
        assert crew.task_of(n), n
    assert crew.task_of("ý tưởng truyện")[0] == "writer" and crew.task_of("ý tưởng")[0] == "planner" and crew.task_of("viết skill") is None


def test_skills_and_model_reach_only_their_role(lead, web):
    say, seen = lead
    assert {r for r in crew.ROLES} == {r["role"] for r in db.q("SELECT DISTINCT role FROM skills")}
    sid = web.post("/api/crew/writer/skills", json={"text": "---\nname: Hài hước\ndescription: Chọc cười\n---\nCâu đầu phải buồn cười."}).json()["id"]
    web.post("/api/crew/writer/skills", json={"name": "Phim", "text": "CHỈ CHO PHIM", "tasks": ["truyen"]})
    assert web.put("/api/crew/writer", json={"model": "model-rieng", "job": "Viết như kể chuyện cười"}).json()["model"] == "model-rieng"
    vid = db.insert("videos", title="T", angle="", format="long", publish_at=time.time()); engine.job_script(vid)
    got = {n: (s, p, m) for n, s, p, m, _ in seen}
    s, p, m = got["kịch bản"]; assert "Câu đầu phải buồn cười." in p and "CHỈ CHO PHIM" not in p and "Viết như kể chuyện cười" in s and m == "model-rieng"
    s, p, m = got["duyệt nội dung"]; assert "buồn cười" not in p and m != "model-rieng" and "Kiểm duyệt" in s
    assert "đóng gói" in got and "chỉnh dựng video" in got and "Lead duyệt kịch bản" in got
    # tắt, xóa; skill mẫu đã xóa không quay lại
    web.put(f"/api/crew/writer/skills/{sid}", json={"name": "Hài hước", "text": "x", "on": False}); assert "## Hài hước" not in crew.brief("kịch bản", "", "")[1]
    for x in crew.skills("seo"): web.delete(f"/api/crew/seo/skills/{x['id']}")
    crew.seed(); assert not crew.skills("seo")
    assert web.post("/api/crew/writer/skills", json={"name": "Dài", "text": "a" * 8001}).status_code == 400 and web.put("/api/crew/writer", json={"on": False}).status_code == 400
    seen.clear(); web.put("/api/crew/seo", json={"on": False}); engine.job_script(vid := db.insert("videos", title="U", angle="", format="long", publish_at=time.time()))
    assert "đóng gói" not in [x[0] for x in seen]


def test_ceo_signs_strategy_and_can_send_it_back(lead, web):
    _, seen = lead
    a = connect("a"); db.insert("goals", text="1000 đăng ký", metric="subscribers", target=1000, channel_id=a)
    drain(); drain()
    w = web.get(f"/api/state?channel={a}").json()["crew"]["waiting"]
    assert len(w) == 1 and w[0]["matter"] == "strategy" and w[0]["what"]["pillars"] and not engine.campaign(engine.channel(a)) and any(t["go"] == "doi" for t in engine.todos())
    assert [x[0] for x in seen].count("chiến lược") == 1  # chờ thì không làm lại
    web.post(f"/api/approvals/{w[0]['id']}", json={"ok": False, "note": "nhắm trẻ em hơn"}); drain()
    assert "nhắm trẻ em hơn" in [x[2] for x in seen if x[0] == "chiến lược"][1]
    w = crew.waiting("strategy", engine.channel(a)); web.post(f"/api/approvals/{w['id']}", json={"ok": True}); drain()
    assert engine.campaign(engine.channel(a)) and db.one("SELECT 1 FROM videos WHERE channel_id=?", a) and web.post(f"/api/approvals/{w['id']}", json={"ok": True}).status_code == 400


def test_lead_drops_returns_and_escalates(lead):
    say, seen = lead; a = connect("a"); ch = engine.channel(a)
    engine.set_strategy(small(schemas.Strategy) and schemas.Strategy.model_validate(small(schemas.Strategy)), False, ch); c = engine.campaign(ch)["id"]
    n = len(small(schemas.Ideas)["ideas"]); titles = lambda: [v["title"] for v in db.q("SELECT title FROM videos ORDER BY id")]
    say["Lead duyệt danh"] = {"drop": [1]}; engine.job_ideas(c); assert len(titles()) == n - 1
    db.run("DELETE FROM videos"); say["Lead duyệt danh"] = {"ok": False, "fix": "gần gũi hơn"}; seen.clear(); engine.job_ideas(c)
    asked = [x[2] for x in seen if x[0] == "ý tưởng"]; assert len(asked) == 2 and "gần gũi hơn" in asked[1] and len(titles()) == n
    db.run("DELETE FROM videos"); say["Lead duyệt danh"] = {"ceo": True, "reason": "đụng thương hiệu"}; engine.job_ideas(c)
    w = crew.waiting("ideas", ch); assert not titles() and w["note"] == "đụng thương hiệu"; crew.decide(w["id"], True); assert len(titles()) == n
    say["Lead duyệt danh"] = RuntimeError("AI hỏng"); db.run("DELETE FROM videos"); engine.job_ideas(c); assert len(titles()) == n  # Lead vắng mặt không làm mất việc


def test_lead_signs_videos_and_owner_overrides(lead, world, web):
    say, seen = lead; connect("a"); vid = make_ready("short"); assert not db.one("SELECT 1 FROM videos WHERE approved>0")
    drain(); assert len(world["videos"]) == 1 and status(vid)["approved"] == 2 and [x for x in seen if x[0].startswith("Lead duyệt video")][0][4] == 1
    say["Lead duyệt video"] = {"ok": False, "fix": "ảnh bìa gây hiểu lầm"}; db.run("UPDATE outputs SET published=0"); two = make_ready("short"); drain(); drain()
    assert len(world["videos"]) == 1 and crew.needs_ceo(status(two)) and [x[0].startswith("Lead duyệt video") for x in seen].count(True) == 2
    s = web.get("/api/state").json(); assert next(v for v in s["videos"] if v["id"] == two)["ask"] and crew.waiting("publish", ref=two)["note"] == "ảnh bìa gây hiểu lầm"
    web.post(f"/api/videos/{two}/approve", json={}); drain(); assert len(world["videos"]) == 2 and not crew.waiting("publish", ref=two)
    # CEO tự duyệt: Lead không được hỏi, chữ ký cũ của Lead không đủ
    db.run("UPDATE outputs SET published=0"); three = make_ready("short"); db.update("videos", three, approved=2); web.put("/api/gates/publish", json={"who": "ceo"}); drain()
    assert config.get("require_approval") and len(world["videos"]) == 2 and crew.needs_ceo(status(three))
    web.post("/api/settings", json={"require_approval": False}); assert crew.gate("publish") == "lead"
    web.put("/api/gates/publish", json={"who": "none"}); assert crew.gate("publish") == "none" and web.put("/api/gates/script", json={"who": "ceo"}).status_code == 400


def test_lead_looks_at_the_comic(lead, world):
    say, _ = lead; connect("a"); crew.set_gate("comic", "lead"); config.put("languages", ["vi"])
    def go():
        vid = db.insert("videos", title="T", angle="", format="short", publish_at=time.time() + 9e5); engine.job_script(vid)
        db.run("DELETE FROM jobs"); engine.job_comic(vid); assert status(vid)["comic"] == "lead"; engine.job_lead_comic(vid); return vid
    vid = go(); assert status(vid)["comic"] == "ok" and db.one("SELECT 1 FROM jobs WHERE kind='render' AND ref=?", vid)
    say["Lead duyệt truyện"] = {"ok": False, "fix": "khung 2 mất mặt"}; vid = go()
    assert status(vid)["comic"] == "wait" and crew.waiting("comic", ref=vid)["note"] == "khung 2 mất mặt"
    engine.film_comic(vid); assert not crew.waiting("comic", ref=vid)


def test_plan_gate_chat_and_polish(lead, web):
    say, seen = lead; a = connect("a"); p = project.create("Game", "Xếp hình", goal="Ra mắt", channel=a); d = engine.desk(a, p)
    engine.set_strategy(schemas.Strategy.model_validate(small(schemas.Strategy)), False, d); crew.set_gate("plan", "ceo")
    engine.job_project_plan(p); w = crew.waiting("plan", d); assert w and not phases.has_open(p)
    act = {**dict.fromkeys(("key", "title", "text", "value", "format"), ""), "do": "decide", "id": w["id"], "key": "ok"}
    assert chat._risky(act) and not chat._risky({**act, "key": "no"})
    chat.perform(act, d); assert phases.has_open(p)
    chat.perform({**act, "do": "skill_add", "id": 0, "key": "editor", "title": "Cắt nhanh", "text": "Mỗi cảnh một ý."}, d); assert crew.skills("editor")[-1]["name"] == "Cắt nhanh"
    # Editor không thêm được số lạ; bản hỏng của SEO bị bỏ
    vid = db.insert("videos", title="T", angle="", format="long", publish_at=time.time()); s = small(schemas.Script)
    say["chỉnh dựng"] = {"cuts": [{"scene": 1, "heading": "Chữ mới", "visual": "stat", "points": [], "stat": "98765"}]}; say["đóng gói"] = {"title": "x" * 140, "thumbnail_text": "a", "description": "b", "tags": []}
    out = crew.polish(status(vid), s); assert out["scenes"][0]["heading"] == "Chữ mới" and out["scenes"][0]["stat"] != "98765" and out["title"] == s["title"] and [c["narration"] for c in out["scenes"]] == [c["narration"] for c in s["scenes"]]
    say["chỉnh dựng"] = RuntimeError("hỏng"); assert crew.polish(status(vid), s)["scenes"] == s["scenes"]
    d1 = web.post("/api/crew/writer/draft", json={"want": "hài hước"}); assert d1.status_code == 200 and d1.json()["text"]
