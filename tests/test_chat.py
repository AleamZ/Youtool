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
    for a in (act("setting", key="require_approval", value="false"), act("setting", key="privacy", value='"public"'), act("strategy"), act("video_approve", id=1)):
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
