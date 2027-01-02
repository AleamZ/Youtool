import json, time

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import ai, config, db, demo, engine, main, media, schemas, voice, youtube


def small(schema, prompt=""):
    """Demo answers cut to two quick scenes."""
    r = demo.answer(schema, prompt).model_dump()
    if schema in (schemas.Script, schemas.Translation):
        r["scenes"] = [r["scenes"][0], r["scenes"][2]]
    return r


@pytest.fixture
def brain(world, monkeypatch):
    calls = []
    def call(provider, system, prompt, schema, note, images=()):
        calls.append(note)
        ai.record("ai", 1000, 0.01, note)
        return json.dumps(small(schema)) if schema else "Dữ kiện: https://example.org"
    monkeypatch.setattr(ai, "_call", call)
    config.put("ai_provider", "anthropic"); config.put("elevenlabs_key", "k"); config.put("google_client_id", "c"); config.put("google_client_secret", "s")
    config.put("last_report", config.today()); config.put("gates", {"strategy": "lead"})  # CEO duyệt chiến lược: xem test_crew
    return calls


def connect(name, lang=None):
    url = youtube.auth_url()
    st = url.split("state=")[1].split("&")[0]
    ch = youtube.finish_login(name, st)
    if lang: db.update("channels", ch["id"], language=lang)
    return ch["id"]


def drain(limit=60):
    for _ in range(limit):
        engine.tick()
        j = engine.claim(False) or engine.claim(True)
        if not j: return
        engine.execute(j)
    raise AssertionError(f"hàng đợi không dừng: {db.q('SELECT kind,ref,status,attempts,error FROM jobs')[-5:]} {db.q('SELECT text FROM events ORDER BY id DESC LIMIT 5')}")


def make_ready(fmt="long", langs=("vi",)):
    config.put("languages", list(langs))
    vid = db.insert("videos", title="T", angle="", format=fmt, publish_at=time.time() - 5)
    engine.job_script(vid); engine.job_render(vid)
    db.run("DELETE FROM jobs")
    assert db.one("SELECT status FROM videos WHERE id=?", vid)["status"] == "ready"
    return vid


def test_goal_to_multilingual_upload(world, brain):
    config.put("languages", ["vi", "en", "es"])
    a = connect("chinh"); db.update("channels", connect("tienganh", "en"), follows=a)
    db.insert("goals", text="1000 đăng ký", metric="subscribers", target=1000)
    drain()
    planned = db.q("SELECT * FROM videos ORDER BY publish_at")
    assert len(planned) == 3 and len({v["publish_at"] for v in planned}) == 3
    assert all(v["publish_at"] > time.time() + 5 * 3600 for v in planned) and not world["videos"]
    first = db.one("SELECT id FROM videos WHERE format='long'")
    db.run("UPDATE videos SET publish_at=? WHERE id=?", time.time() - 1, first["id"])
    drain()
    vs = list(world["videos"].values())
    assert sorted(v["who"] for v in vs) == ["chinh", "tienganh"]
    m, e = sorted(vs, key=lambda v: v["who"])
    assert set(m["localizations"]) == {"es"} and "localizations" not in e
    assert m["snippet"]["defaultAudioLanguage"] == "vi" and e["snippet"]["title"] == "Why is the sky blue?"
    assert sorted(c[1]["language"] for c in world["captions"]) == ["en", "es", "vi"] and len(world["thumbs"]) == 2
    assert b"-->" in world["captions"][0][2]
    o = {x["language"]: x for x in db.q("SELECT * FROM outputs WHERE video_id=?", first["id"])}
    assert abs(o["es"]["duration"] - o["vi"]["duration"]) < .2  # lồng tiếng khớp thời lượng video
    assert {v for v, _ in world["tts"]} == {"Vvi", "Ven", "Ves"} and world["branding"]["brandingSettings"]["channel"]["description"]
    drain()
    assert brain.count("ý tưởng") == 1 and len(world["videos"]) == 2  # không đăng dồn, không đăng lặp
    engine.job_stats(0); engine.job_report(0)
    r = db.one("SELECT * FROM reports")
    assert "lồng tiếng" in r["body"] and json.loads(r["facts"])["tong_dang_ky"] == 14


@pytest.mark.parametrize("mode", ["half", "lost"])
def test_upload_resumes_without_duplicates(world, brain, mode):
    connect("a"); make_ready("short")
    world["fail"] = mode
    engine.tick(); j = engine.claim(False)
    while j["kind"] != "publish": engine.execute(j); engine.tick(); j = engine.claim(False)
    engine.execute(j)
    assert db.one("SELECT status FROM jobs WHERE id=?", j["id"])["status"] == "queued"
    db.run("UPDATE jobs SET run_at=0")
    drain()
    assert len(world["videos"]) == 1 and len(world["sessions"]) == 1
    assert db.one("SELECT youtube_id FROM outputs")["youtube_id"] == "vid1"


def test_quota_login_and_approval(world, brain):
    connect("a"); vid = make_ready("short")
    config.put("require_approval", True); drain(); assert not world["sessions"]
    engine.resume_video(vid); world["quota"] = 1; drain()
    j = db.one("SELECT * FROM jobs WHERE kind='publish'"); assert j["status"] == "queued" and j["run_at"] > time.time() + 3000 and j["attempts"] == 0
    world.pop("quota"); world["revoked"] = 1; youtube._cache.clear(); db.run("UPDATE jobs SET run_at=0"); drain()
    assert db.one("SELECT status FROM channels")["status"] == "need_login" and any("Đăng nhập Google lại" in t for t in engine.todo())
    world.pop("revoked"); connect("a"); drain()
    assert len(world["videos"]) == 1


def test_failed_publish_lets_the_next_video_through(world, brain, monkeypatch):
    connect("a"); a, b = make_ready("short"), make_ready("short")
    real = youtube.upload
    monkeypatch.setattr(youtube, "upload", lambda o, v, *x: (_ for _ in ()).throw(youtube.YTError("hỏng", 400)) if v["id"] == a else real(o, v, *x))
    for _ in range(5): db.run("UPDATE jobs SET run_at=0"); drain()
    assert db.one("SELECT status FROM videos WHERE id=?", a)["status"] == "held" and db.one("SELECT status FROM videos WHERE id=?", b)["status"] == "published"


def test_caps_pause_and_review(world, brain, monkeypatch):
    db.insert("goals", text="g")
    config.put("cap_ai_calls", 0); drain()
    assert not brain and db.one("SELECT run_at FROM jobs WHERE kind='strategy'")["run_at"] > time.time()
    config.put("cap_ai_calls", 60); config.put("cap_voice_chars", 10)
    vid = db.insert("videos", title="T", angle="", format="short", publish_at=1)
    engine.job_script(vid)
    with pytest.raises(ai.CapReached): engine.job_render(vid)
    assert not world["tts"]
    monkeypatch.setattr(engine, "review", lambda *a: schemas.Review(ok=False, score=20, issues=["bịa số liệu"]))
    v2 = db.insert("videos", title="U", angle="", format="short", publish_at=1)
    engine.job_script(v2)
    assert db.one("SELECT status FROM videos WHERE id=?", v2)["status"] == "held"
    config.put("paused", True); db.run("DELETE FROM jobs"); engine.tick(); assert not db.q("SELECT * FROM jobs")


def test_demo_never_uploads(world):
    connect_cfg = {"ai_provider": "demo", "google_client_id": "c", "google_client_secret": "s", "use_blender": False, "last_report": config.today()}
    for k, v in connect_cfg.items(): config.put(k, v)
    connect("a"); db.insert("goals", text="g"); drain()
    v = db.one("SELECT * FROM videos WHERE status='demo_done'"); assert v
    db.run("UPDATE videos SET publish_at=0"); drain()
    engine.job_publish(db.one("SELECT id FROM outputs")["id"])
    assert not world["sessions"]


def test_web_security(world):
    with TestClient(main.app, base_url="http://localhost") as c:
        assert c.get("/api/state").status_code == 401 and c.get("/files/1/video").status_code == 401
        assert c.post("/api/login", json={"password": "sai"}).status_code == 401
        assert c.post("/api/login", json={"password": "mat-khau-thu-1"}).status_code == 200
        assert c.post("/api/settings", json={"paused": True}).status_code == 403  # thiếu tiêu đề chống giả mạo
        c.headers["X-YouTool"] = "1"
        assert c.post("/api/settings", json={"elevenlabs_key": "bi-mat-123", "videos_per_week": 5}).status_code == 200
        assert "bi-mat-123" not in c.get("/api/state").text and config.get("elevenlabs_key") == "bi-mat-123"
        assert b"bi-mat-123" not in (db.DATA / "youtool.db").read_bytes() + (db.DATA / "youtool.db-wal").read_bytes()
        for bad in ({"admin_hash": "x"}, {"videos_per_week": 99}, {"languages": []}, {"privacy": "x"}, {"timezone": "../etc"}):
            assert c.post("/api/settings", json=bad).status_code == 400
        assert c.post("/mcp", json={}).status_code == 401
        for _ in range(12): r = c.post("/api/login", json={"password": "sai"})
        assert r.status_code == 429
        main.fails.clear()  # không khóa đăng nhập của các bài thử sau


def test_mcp_runs_a_channel(world, brain):
    config.put("ai_provider", "mcp"); config.put("languages", ["vi", "en"])
    with TestClient(main.app, base_url="http://x") as c:
        h = {"Authorization": f"Bearer {config.get('mcp_token')}", "Accept": "application/json, text/event-stream"}
        n = [0]
        def rpc(method, **p):
            n[0] += 1
            r = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": n[0], "method": method, "params": p}); assert r.status_code == 200, r.text
            return r.json()["result"]
        rpc("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "t", "version": "1"})
        assert len(rpc("tools/list")["tools"]) == 16
        def tool(name, **a): return rpc("tools/call", name=name, arguments=a)
        assert not tool("set_strategy", strategy=small(schemas.Strategy)).get("isError")
        vid = int(tool("add_video", title="T", angle="A", format="short")["content"][0]["text"])
        drain(); assert db.one("SELECT status FROM videos")["status"] == "needs_script"
        assert tool("submit_script", video_id=vid, script={"title": "x"})["isError"]
        assert not tool("submit_script", video_id=vid, script=small(schemas.Script)).get("isError")
        drain(); assert "en" in tool("get_status")["content"][0]["text"]
        assert db.one("SELECT status FROM videos")["status"] == "needs_translation"
        assert not tool("submit_translation", video_id=vid, language="en", translation=small(schemas.Translation)).get("isError")
        drain(); assert db.one("SELECT status FROM videos")["status"] == "ready"
        assert tool("update_setting", key="cap_ai_usd", value="999")["isError"] and tool("update_setting", key="paused", value="false")["isError"]
        tool("pause"); assert config.get("paused")
    assert not brain  # AI trong máy không bị gọi


@pytest.mark.parametrize("lang,text", [("vi", "Vì sao bầu trời lại có màu xanh biếc"), ("ja", "空はなぜ青いのでしょうか光の散乱について"), ("th", "ทำไมท้องฟ้าถึงเป็นสีฟ้าในตอนกลางวัน"),
                                       ("hi", "आसमान नीला क्यों होता है YouTube"), ("ar", "لماذا السماء زرقاء"), ("ko", "하늘은 왜 파란색일까요"), ("zh", "天空为什么是蓝色的")])
def test_text_fits_every_script(lang, text):
    lines, size = media.fit(text * 3, lang, 90, 900, 3)
    assert lines and all(media.width(x, lang, size) <= 901 for x in lines)
    covered = media._face(lang)[2] | media._face("en")[2]
    assert all(ord(c) in covered for c in text)
    ch = voice._chunks(text, 4.0, None, lang)
    assert ch[0][0] == 0 and ch[-1][1] == 4.0 and "".join(c[2] for c in ch).replace(" ", "") == text.replace(" ", "")


def test_anthropic_request_shape(world, monkeypatch):
    """The real SDK builds the request; only the network is replaced."""
    import anthropic
    seen = {}
    def handler(req):
        seen.update(json.loads(req.content), beta=req.headers.get("anthropic-beta"))
        ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 0}}},
              {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
              {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": json.dumps(small(schemas.Review))}},
              {"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 500}}, {"type": "message_stop"}]
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text="".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev))
    real = anthropic.Anthropic
    monkeypatch.setattr(anthropic, "Anthropic", lambda **k: real(http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)), **k))
    config.put("ai_provider", "anthropic"); config.put("anthropic_key", "k")
    assert ai.ask(schemas.Review, "s", "p", "n").score == 90
    assert seen["output_config"]["format"]["schema"]["additionalProperties"] is False and seen["fallbacks"] == "default" and "thinking" not in seen
    assert abs(ai.used("ai")["usd"] - 0.014) < 1e-9
    for s in (schemas.Script, schemas.Strategy, schemas.Ideas, schemas.Translation, schemas.ReportText): anthropic.transform_schema(s)


def test_google_button(world):
    """The user only presses one button; the OAuth client is loaded once from Google's file."""
    good = {"client_id": "x.apps.googleusercontent.com", "client_secret": "s"}
    with TestClient(main.app, base_url="http://localhost:8090", follow_redirects=False) as c:
        c.headers["X-YouTool"] = "1"
        c.post("/api/login", json={"password": "mat-khau-thu-1"})
        assert c.post("/api/youtube/connect").status_code == 400
        for bad in ("x", "[]", '{"installed":{}}', json.dumps({"web": {**good, "redirect_uris": ["https://a.b/c"]}})):
            assert c.post("/api/youtube/client", json={"text": bad}).status_code == 400
        assert c.post("/api/youtube/client", json={"text": json.dumps({"installed": good})}).status_code == 200
        r = c.post("/api/youtube/connect").json()
        assert not r["paste"] and "redirect_uri=http%3A%2F%2Flocalhost%3A8090%2Foauth%2Fcallback" in r["url"]
        st = r["url"].split("state=")[1].split("&")[0]
        assert "kenh=loi" in c.get("/oauth/callback?code=A&state=sai").headers["location"]
        r = c.get(f"/oauth/callback?code=A&state={st}")
        assert "kenh=ok" in r.headers["location"] and db.one("SELECT title FROM channels")["title"] == "Kênh A"
        r = c.post("/api/youtube/connect", headers={"host": "192.168.1.5:8080"}).json()
        assert r["paste"] and "localhost%3A8080" in r["url"]
        assert c.post("/api/youtube/connect", headers={"host": "localhost.evil.com"}).json()["paste"]
