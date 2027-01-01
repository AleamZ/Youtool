"""The owner's chat: orders are carried out, risky ones wait for a press, and nothing outside the list is possible."""
import json, time

import pytest

from conftest import Fake  # noqa: F401
from app import ai, chat, config, db, engine, schemas
from test_all import brain, connect, make_ready, small  # noqa: F401
from test_review import web  # noqa: F401


def act(do, **kw):
    return {"do": do, "id": 0, "title": "", "text": "", "key": "", "value": "", "format": "", **kw}


@pytest.fixture
def say(world, brain, web, monkeypatch):
    connect("main", "vi"); turns, prompts = [], []
    def call(provider, system, prompt, schema, note):
        if note == "chat":
            prompts.append(prompt)
            reply, *acts = turns.pop(0)
            return json.dumps({"reply": reply, "actions": acts})
        return json.dumps(small(schema)) if schema else ""
    monkeypatch.setattr(ai, "_call", call)
    def go(text, *ts):
        turns[:] = ts; prompts.clear()
        r = web.post("/api/chat", json={"text": text}); assert r.status_code == 200, r.text
        for _ in range(200):
            m = web.get("/api/chat").json()[-1]
            if m["state"] != "working": return m
            time.sleep(.05)
    go.prompts = prompts; go.turns = lambda ts: (turns.__setitem__(slice(None), ts), prompts.clear())
    return go


def test_orders(say, web):
    config.put("paused", True)
    m = say("làm shorts về điện, tuần 5 video, rồi chạy tiếp", ("Đang làm", act("video_add", title="Tiết kiệm điện", format="short", value="2030-01-02T19:00"),
            act("setting", key="videos_per_week", value="5"), act("start")), ("Xong cả ba việc.",))
    v = db.one("SELECT * FROM videos")
    assert m["text"] == "Xong cả ba việc." and [a["state"] for a in m["actions"]] == ["done"] * 3
    assert (v["title"], v["format"], v["channel_id"]) == ("Tiết kiệm điện", "short", 1) and "2030" in m["actions"][0]["result"]
    assert engine.cfg(engine.channel(), "videos_per_week") == 5 and config.get("paused") is False
    assert "làm shorts về điện" in say.prompts[0] and "Đã thêm video #1" in say.prompts[1]  # kết quả thật được đưa lại cho AI
    m = say("hủy nó đi", ("Hủy nhé", act("video_cancel", id=1)), ("Bấm xác nhận giúp tôi.",))
    assert "làm shorts về điện" in say.prompts[0] and m["actions"][0]["state"] == "pending" and db.one("SELECT status s FROM videos")["s"] == "planned"
    url = f"/api/chat/{m['id']}/0"
    assert web.post(url, json={"yes": True}).status_code == 200 and db.one("SELECT status s FROM videos")["s"] == "cancelled"
    assert web.post(url, json={"yes": True}).status_code == 400
    for a in (act("setting", key="require_approval", value="false"), act("setting", key="privacy", value='"public"'), act("video_approve", id=1)):
        assert say("x", ("a", a), ("b",))["actions"][0]["state"] == "pending", a


def test_limits_and_errors(say, web):
    db.insert("channels", yt_id="UCz", title="Khác", token="t", follows=None)
    other = db.insert("videos", title="Của kênh khác", channel_id=2, status="planned")
    m = say("x", ("a", act("setting", key="cap_ai_usd", value="9999"), act("video_time", id=other, value="2030-01-01T10:00"), act("video_add", title="B", value="mai")), ("Không làm được.",))
    assert [a["state"] for a in m["actions"]] == ["failed"] * 3 and config.get("cap_ai_usd") == 10 and db.one("SELECT COUNT(*) n FROM videos")["n"] == 1
    same = ("lặp", act("goal_add", text="1000 đăng ký", key="subscribers", value="1.000"))
    m = say("đặt mục tiêu", same, same)
    assert len(m["actions"]) == 1 and db.one("SELECT text,target FROM goals") == {"text": "1000 đăng ký", "target": 1000}
    config.put("cap_ai_calls", 0)
    db.run("INSERT INTO usage(ts,day,provider,units,usd) VALUES(1,?,'ai',1,0)", config.today())
    assert say("alo")["state"] == "error"
    config.put("ai_provider", "none")
    assert web.post("/api/chat", json={"text": "alo"}).status_code == 400
    db.run("INSERT INTO chat(ts,role,text,state) VALUES(1,'ai','','working')"); chat.recover()
    assert not db.one("SELECT 1 FROM chat WHERE state='working'")


def test_rewrite_keeps_or_rebuilds(say, monkeypatch):
    vid = make_ready("short", ("vi",)); work = engine.workdir(vid, "vi")
    s = small(schemas.Script); s["scenes"][0]["narration"] = "Mở đầu mới."
    monkeypatch.setattr(ai, "ask", lambda schema, *a: schema.model_validate(s if schema is schemas.Script else {"ok": True, "score": 90, "issues": []}))
    assert "dựng lại cảnh" in engine.rewrite(vid, "đổi câu đầu")
    assert not (work / "a00.mp3").exists() and (work / "a01.mp3").exists()
    s["scenes"].append(s["scenes"][0])
    assert "viết lại" in engine.rewrite(vid, "thêm cảnh") and not work.exists()
    assert len(json.loads(db.one("SELECT script x FROM videos WHERE id=?", vid)["x"])["main"]["scenes"]) == 3
    db.run("UPDATE jobs SET status='running' WHERE kind='render'")
    s["scenes"].pop()
    with pytest.raises(ValueError, match="đang được dựng"): engine.rewrite(vid, "bớt cảnh")


def test_files_and_mentions(say, web, monkeypatch, tmp_path):
    import io
    from PIL import Image
    from app import attach
    seen = []
    def call(provider, system, prompt, schema, note, images=()):
        seen.append(([str(p) for p in images], prompt))
        r, *a = ts.pop(0)
        return json.dumps({"reply": r, "actions": a})
    monkeypatch.setattr(ai, "_call", call)
    def go(text, *turns, **kw):
        ts[:] = turns; seen.clear()
        r = web.post("/api/chat", json={"text": text, **kw}); assert r.status_code == 200, r.text
        for _ in range(200):
            m = web.get("/api/chat").json()
            if m[-1]["state"] != "working": return m
            time.sleep(.05)
    ts = []; b = io.BytesIO(); Image.new("RGBA", (3000, 60), (255, 0, 0, 0)).save(b, "PNG")
    up = lambda name, data: web.post("/api/chat/files", params={"name": name}, content=data)
    pic, doc = up("../ảnh.png", b.getvalue()).json(), up("so.csv", "a,b\n1,2\napi_key: sk-abcdefghijklmnop123".encode()).json()
    assert pic["name"] == "ảnh.png" and pic["kind"] == "image" and not [f for f in attach.folder().iterdir() if f.name.startswith("tai-")]
    for bad in (("a.png", b"x"), ("a.exe", b"x"), ("a.txt", b"  "), ("a.pdf", b"khong phai pdf"), ("a.mp4", b"x")): assert up(*bad).status_code == 400, bad
    assert web.get(f"/api/chat/files/{pic['id']}?view=true").headers["content-type"] == "image/jpeg" and web.get(f"/api/chat/files/{doc['id']}?view=true").status_code == 404
    # nhắc tới dự án trong chat chung: việc chạy trong dự án đó
    pid = web.post("/api/projects", json={"name": "Ngọc Trai", "brief": "Game biển"}).json()["id"]
    vid = db.insert("videos", title="Rùa đi học", status="planned", project_id=pid, channel_id=1, publish_at=time.time() + 9e5)
    found = web.get("/api/mentions", params={"q": "ngoc"}).json(); assert [(x["t"], x["name"]) for x in found] == [("project", "Ngọc Trai")]
    assert [x["t"] for x in web.get("/api/mentions", params={"q": "rua", "project": pid}).json()] == ["video"]
    m = go("lưu ảnh này vào @Ngọc Trai, như @Rùa đi học", ("Làm đây", act("attach_save", id=pic["id"], text="bìa"), act("note_save", title="Ghi", text="chữ")), ("Xong.",), files=[pic["id"], doc["id"]],
           refs=[{"t": "project", "id": pid}, {"t": "video", "id": vid}, {"t": "video", "id": 999}, {"t": "channel", "id": 1}])
    assert [a["state"] for a in m[-1]["actions"]] == ["done", "done"], m
    assert len(seen[0][0]) == 1 and "1 | 2" in seen[0][1] and "sk-abcdef" not in seen[0][1] and "Game biển" in seen[0][1] and "nhắc tới" in seen[0][1]
    assert db.one("SELECT name,note FROM assets WHERE project_id=?", pid) == {"name": "ảnh.jpg", "note": "bìa"} and db.one("SELECT title FROM notes WHERE project_id=?", pid)["title"] == "Ghi"
    assert [r["name"] for r in m[-2]["refs"]] == ["Ngọc Trai", "Rùa đi học"] and [f["name"] for f in m[-2]["files"]] == ["ảnh.png", "so.csv"] and m[-1]["by"]["provider"] == config.get("ai_provider")
    go("nó màu gì?", ("Đỏ",)); assert len(seen[0][0]) == 1 and "gửi ở tin nhắn trước" in seen[0][1]  # câu hỏi tiếp vẫn thấy ảnh
    assert web.post("/api/chat", json={"text": "x", "files": [pic["id"]]}).status_code == 400 and web.post("/api/chat", json={"text": ""}).status_code == 400
    m = go("đọc", ("a", act("attach_read", id=doc["id"]), act("attach_read", id=9999)), ("b",)); assert "1 | 2" in seen[1][1] and m[-1]["actions"] == []
    with pytest.raises(ValueError): attach.read(doc["id"], "project_id=77")  # tệp của cuộc trò chuyện khác
    left = up("b.txt", b"chu").json(); db.run("UPDATE chat_files SET created=1 WHERE id=?", left["id"]); attach.sweep()
    assert not db.one("SELECT 1 FROM chat_files WHERE id=?", left["id"]) and attach.path(attach.file(doc["id"])).exists()
    assert go("", ("ok",), files=[up("c.txt", b"chu").json()["id"]])[-1]["text"] == "ok"


def test_only_what_matters_is_sent(say, web):
    """A big project: the question's own facts go in full, the rest as a list the AI can open."""
    from app import phases, recall
    pid = web.post("/api/projects", json={"name": "Ngọc Trai", "brief": "Game biển"}).json()["id"]
    phases.save_note(pid, "Luật", "Không nói giá")
    ids = [phases.save_note(pid, f"Tài liệu {i}", f"Chuyện số {i}. " + "nền chung " * 300, source="file") for i in range(30)]
    gold = phases.save_note(pid, "Nhân vật rùa", "Rùa Bin thích ăn sứa. " + "nền chung " * 100, source="file")
    for i in range(60): db.insert("assets", project_id=pid, kind="image", name=f"anh{i}.png", file=f"{i}.png", note="Cá heo nhảy" if i == 41 else "cảnh biển " * 20, duration=0, width=1, height=1)
    ph = db.insert("phases", project_id=pid, name="Ra mắt", goal="Đạt mốc", status="running", position=1)
    for i in range(20): db.insert("steps", project_id=pid, phase_id=ph, kind="ai", title=f"Bước {i}", detail="chi tiết dài " * 40 + f"cuối{i}", status="todo", position=i)
    d = engine.desk(pid=pid); small_, full = chat._context(d, "Rùa Bin thích ăn gì?"), chat.mcp_server.get_status(0, pid)
    n = lambda x: len(json.dumps(x, ensure_ascii=False))
    assert n(small_) < n(full) / 3, (n(small_), n(full))
    u = small_["du_an"]; assert "thích ăn sứa" in str(u["kien_thuc"]) and "Không nói giá" in str(u["kien_thuc"]) and len(u["kien_thuc_khac"]) + len(u["kien_thuc"]) == 32
    assert "Cá heo" in str(recall.assets(pid, "ảnh cá heo đâu")["tu_lieu"]) and u["tu_lieu_khac"]["so_luong"]["ảnh"] >= 50
    assert len(small_["ke_hoach"][0]["cac_buoc"]) == 20 and "cuối3" not in str(small_["ke_hoach"])
    look = lambda **k: chat.perform(act("look_up", **k), d)
    assert "cuối19" in look(key="ke_hoach", id=ph) and "thích ăn sứa" in look(key="kien_thuc", text="sứa") and "Chuyện số 7." in look(key="kien_thuc", id=ids[7])
    assert "Cá heo" in look(key="tu_lieu", text="cá heo") and "value = 14000" in look(key="kien_thuc") and look(key="chien_luoc")
    for bad in (act("look_up", key="x"), act("look_up", key="kien_thuc", id=99999)):
        with pytest.raises(ValueError): chat.perform(bad, d)
    with pytest.raises(ValueError): chat.perform(act("look_up", key="kien_thuc"), engine.desk())
    # dự án nhỏ gửi nguyên như cũ
    p2 = web.post("/api/projects", json={"name": "Nhỏ", "brief": "x"}).json()["id"]; phases.save_note(p2, "A", "chữ")
    assert chat._context(engine.desk(pid=p2), "gì")["du_an"] == {k: v for k, v in chat.mcp_server.get_status(0, p2)["du_an"].items()}
    # trong một lượt chat: AI tra rồi trả lời, việc tra không hiện cho chủ kênh
    say.turns([["Để xem", act("look_up", key="kien_thuc", id=gold)], ["Ăn sứa"]])
    web.post("/api/chat", json={"text": "@Ngọc Trai rùa ăn gì", "refs": [{"t": "project", "id": pid}]})
    for _ in range(100):
        m = web.get("/api/chat").json()[-1]
        if m["state"] != "working": break
        time.sleep(.05)
    assert m["text"] == "Ăn sứa" and m["actions"] == [] and "thích ăn sứa" in say.prompts[1] and say.prompts[0].count("Bước 19") == 1


def test_loose_json_needs_no_second_call(world, monkeypatch):
    asked = []
    def brain_(*a, **k): asked.append(1); return texts.pop(0)
    monkeypatch.setattr(ai, "_brain", brain_); config.put("ai_provider", "openai")
    texts = ['Đây ạ:\n```json\n{"reply": "ok", "actions": [{"do": "video_time", "id": "#7", "value": null}, {"do": "setting", "key": "languages", "value": ["vi"], "note": "x"}]}\n```\nXong {nhé}', '{"reply": "chỉ trả lời"}']
    a, b = ai.ask(chat.Turn, "", "", "chat").actions; assert (a.id, a.value, a.format, b.value) == (7, "", "", '["vi"]')
    assert ai.ask(chat.Turn, "", "", "chat").actions == [] and len(asked) == 2
    texts = ['{"reply": "x", "actions": [{"do": "xoa_het"}]}', '{"reply": "y", "actions": []}']; assert ai.ask(chat.Turn, "", "", "chat").reply == "y" and len(asked) == 4
    s = chat.Turn.model_json_schema(); assert set(s["required"]) == {"reply", "actions"} and len(s["$defs"]["Action"]["required"]) == 7
