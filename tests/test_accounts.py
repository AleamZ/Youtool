"""Several accounts per AI service, and what happens when one runs out."""
import json
import time

import httpx
import pytest

from app import accounts, ai, config, db, engine, media, tools, voice
from test_review import web  # noqa: F401


def eleven(monkeypatch, spent, free=(), hit=None):
    """ElevenLabs where the keys in `spent` have no credit left."""
    hit = [] if hit is None else hit
    def post(url, headers, json, timeout):
        k = headers["xi-api-key"]; hit.append(k); rq = httpx.Request("POST", url)
        if k in spent: return httpx.Response(402, json={"detail": {"type": "payment_required", "code": "insufficient_credits"}}, request=rq)
        if k == "nghi": return httpx.Response(401, json={"detail": {"status": "detected_unusual_activity"}}, request=rq)
        if k == "nhanh": return httpx.Response(429, json={"detail": {"code": "rate_limit_exceeded"}}, request=rq)
        if k == "khac": return httpx.Response(404, json={"detail": {"code": "voice_not_found"}}, request=rq)
        import base64, subprocess
        return httpx.Response(200, json={"audio_base64": base64.b64encode(subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", "-f", "mp3", "-"], capture_output=True).stdout).decode()}, request=rq)
    monkeypatch.setattr(voice.httpx, "post", post)
    monkeypatch.setattr(accounts, "_eleven", lambda: {"next_character_count_reset_unix": time.time() + 7200})
    config.put("voices", {"vi": "V"})
    return hit


def test_next_account_takes_over(world, tmp_path, monkeypatch):
    db.run("DELETE FROM accounts")
    hit, E, say = eleven(monkeypatch, {"k1"}), "elevenlabs_key", lambda n: voice.speak("Xin chào", "vi", tmp_path / f"{n}.mp3")
    a, b = accounts.add(E, "Một", "k1"), accounts.add(E, "", "k2")
    with pytest.raises(ValueError, match="đã có"): accounts.add(E, "", "k2")
    say(1); assert hit == ["k1", "k2"]; say(2); assert hit[2:] == ["k2"]  # lần sau không hỏi lại tài khoản đã hết
    p = accounts.public()[E]; assert p[0]["state"] == "empty" and p[0]["until"] > time.time() + 6000 and p[1]["using"] and p[1]["today"]["units"] == 16 and p[0]["today"] is None
    assert ai.used("voice")["units"] == 16 and "k1" not in json.dumps(accounts.public()) + "".join(e["text"] for e in db.q("SELECT text FROM events"))
    db.update("accounts", a, until=time.time() - 1); assert config.get(E) == "k1"  # tới hạn thì dùng lại tài khoản đầu
    accounts.prefer(b); assert config.get(E) == "k2"
    # mọi tài khoản đều hết: việc đợi, không thành lỗi
    eleven(monkeypatch, {"k1", "k2"})
    with pytest.raises(voice.VoiceError) as e: say(3)
    assert 600 <= e.value.wait <= 7300
    monkeypatch.setitem(engine.JOBS, "stats", lambda r: (_ for _ in ()).throw(e.value)); j = db.enqueue("stats"); j = db.one("SELECT * FROM jobs ORDER BY id DESC LIMIT 1"); engine.execute(j)
    j = db.one("SELECT * FROM jobs WHERE id=?", j["id"]); assert j["status"] == "queued" and j["attempts"] == 0 and j["run_at"] > time.time() + 500


def test_no_dodging(world, tmp_path, monkeypatch):
    """A speed limit or a suspicious-activity block stays with its account, and a free tier is never rotated in."""
    E = "elevenlabs_key"
    for bad in ("nhanh", "nghi"):
        db.run("DELETE FROM accounts"); hit = eleven(monkeypatch, set()); accounts.add(E, "", bad); accounts.add(E, "", "k2")
        with pytest.raises(voice.VoiceError): voice.speak("a", "vi", tmp_path / "x.mp3")
        assert hit == [bad] and accounts.rows(E)[0]["state"] == "ok"
    db.run("DELETE FROM accounts"); hit = eleven(monkeypatch, {"k1"}); accounts.add(E, "", "k1"); db.update("accounts", accounts.add(E, "", "k2"), tier="free")
    with pytest.raises(voice.VoiceError): voice.speak("a", "vi", tmp_path / "x.mp3")
    assert hit == ["k1"]
    accounts.add(E, "", "khac"); db.run("UPDATE accounts SET state='ok'")  # tài khoản sau không có giọng này: báo lý do đầu tiên
    with pytest.raises(voice.VoiceError, match="402"): voice.speak("a", "vi", tmp_path / "x.mp3")
    for t, want in (("OpenAI 429 rate_limit_exceeded", ""), ("You exceeded your current quota, please check your plan", "empty"), ("User is locked. Reason: Exhausted balance", "empty"), ("Claude API trả lỗi 400: Your credit balance is too low", "empty"),
                    ("Meshy trả lỗi 402 (hết tiền trong tài khoản)", "empty"), ("Dịch vụ ảnh trả lỗi 401 (API key không đúng)", "bad"), ("trả lỗi 500", "")):
        assert accounts.state(t) == want, t


def test_plans_wait_or_use_backup(world, monkeypatch):
    db.run("DELETE FROM accounts"); config.put("ai_provider", "codex"); config.put("codex_auth", "plan"); calls, models = [], []
    def call(provider, system, prompt, schema, note, images=()):
        calls.append(provider); models.append(ai.own(provider, "model"))
        if provider == "codex": raise ai._tired("codex", True, "You've hit your usage limit. Try again later.")
        return '{"ok": true}'
    monkeypatch.setattr(ai, "_call", call); ask = lambda: ai.ask(ai.Ping, "s", "p", "n")
    x = accounts.add("codex_plan", "Gói hai"); rs = accounts.rows("codex_plan"); assert [r["tier"] for r in rs] == ["may", ""]
    assert accounts.plan_env("codex_plan") == {} and accounts.plan_env("codex_plan", accounts.of(x))["CODEX_HOME"].endswith(str(x))
    with pytest.raises(ai.AIError) as e: ask()
    assert e.value.wait > 3000 and calls == ["codex"]
    with pytest.raises(ai.AIError, match="hết lượt"): ask()
    assert calls == ["codex"]  # không gọi nữa, cũng không tự nhảy sang gói hai
    config.put("ai_backup", "anthropic"); config.put("anthropic_model", "claude-sonnet-5-6"); config.put("anthropic_key", "k")
    assert ask().ok and calls == ["codex", "anthropic"] and models[-1] == "claude-sonnet-5-6" and models[0] == config.get("codex_model")
    with pytest.raises(ai.AIError): ai.test()  # kiểm tra là kiểm tra bộ não chính
    accounts.prefer(x); assert "tai-khoan" in accounts.plan_env("codex_plan")["CODEX_HOME"]; h = accounts.home(accounts.of(x)); assert h.exists()
    with pytest.raises(ValueError): accounts.remove(rs[0]["id"])
    accounts.remove(x); assert not h.exists()


def test_old_keys_and_api(world, web):
    db.run("DELETE FROM accounts"); db.run("INSERT OR REPLACE INTO settings(key,value) VALUES('meshy_key',?)", json.dumps(config.encrypt("cu-123")))
    accounts.adopt(); assert config.get("meshy_key") == "cu-123" and not db.one("SELECT 1 FROM settings WHERE key='meshy_key'")
    sign = accounts.sign_of("meshy_key")
    r = web.post("/api/accounts", json={"service": "meshy_key", "name": "B", "key": "moi-456"}); assert r.status_code == 200; i = r.json()["id"]
    assert web.post(f"/api/accounts/{i}/first").status_code == 200 and config.get("meshy_key") == "moi-456" and accounts.sign_of("meshy_key") == sign
    t = web.get("/api/accounts").text; assert "moi-456" not in t and "cu-123" not in t and web.get("/api/state").json()["settings"]["meshy_key"] is True
    assert web.request("DELETE", f"/api/accounts/{i}").status_code == 200 and config.get("meshy_key") == "cu-123"
    assert web.post("/api/accounts", json={"service": "x", "key": "y"}).status_code == 400 and web.post("/api/accounts", json={"service": "fal_key", "key": " "}).status_code == 400


def test_plan_has_no_daily_cap_and_shows_who(world, web, tmp_path, monkeypatch):
    import base64, subprocess
    from app import activity, tools
    db.run("DELETE FROM accounts"); config.put("ai_provider", "codex"); config.put("codex_auth", "plan"); config.put("cap_ai_calls", 2)
    n = []
    monkeypatch.setattr(ai, "_call", lambda *a: n.append(1) or ai.record("ai", 1, 0, "x (gói ChatGPT)") or '{"ok":true}')
    for _ in range(4): ai.ask(ai.Ping, "", "", "x")
    assert len(n) == 4 and ai.paid()["n"] == 0 and not ai.blocked()
    config.put("ai_provider", "openai")
    for _ in range(2): ai.record("ai", 1, .1, "x")
    with pytest.raises(ai.CapReached, match="bạn đặt"): ai.ask(ai.Ping, "", "", "x")
    j = db.insert("jobs", kind="report", ref=5, status="queued", run_at=time.time() + 9e4, error=ai.blocked()[0] + ": 2", updated=1)
    engine.unblock(); assert db.one("SELECT run_at r FROM jobs WHERE id=?", j)["r"] > time.time() + 100
    config.put("ai_provider", "codex"); engine.unblock(); assert db.one("SELECT run_at r FROM jobs WHERE id=?", j)["r"] <= time.time()
    # ai đang đăng nhập
    b = base64.urlsafe_b64encode(json.dumps({"email": "a@example.com", "https://api.openai.com/auth": {"chatgpt_plan_type": "plus"}}).encode()).decode().rstrip("=")
    (tmp_path / "auth.json").write_text(json.dumps({"tokens": {"id_token": f"h.{b}.bi-mat"}}))
    monkeypatch.setattr(tools, "_exe", lambda w: w); monkeypatch.setattr(tools, "_seat", lambda w, a: {"CODEX_HOME": str(tmp_path)})
    out = json.dumps({"loggedIn": True, "email": "b@example.com", "subscriptionType": "max"}).encode()
    monkeypatch.setattr(tools.subprocess, "run", lambda c, **k: subprocess.CompletedProcess(c, 0, out, b""))
    r = web.get("/api/accounts/who"); d = r.json()
    assert d["codex_plan"]["0"] == {"ok": True, "email": "a@example.com", "plan": "plus"} and d["claude_plan"]["0"]["email"] == "b@example.com" and "bi-mat" not in r.text
    accounts.add("meshy_key", "", "msy_abcdefghijklmnop1234"); p = accounts.public()
    assert p["meshy_key"][0]["tail"] == "1234" and p["claude_plan"][0]["tier"] == "may" and "abcdefgh" not in json.dumps(p)


def test_each_brain_keeps_its_own_settings(world, monkeypatch):
    from app import models
    for k, v in {"ai_model": "c", "ai_effort": "high", "ai_research": False, "backup_model": "gpt-rieng", "ai_provider": "claude_agent", "ai_backup": "openai"}.items(): config.put(k, v)
    config.split_brains(); config.split_brains()
    assert config.get("claude_model") == "claude-opus-5-6" and config.get("openai_model") == "gpt-rieng" and config.get("codex_effort") == config.get("claude_effort") == "high" and not ai.own("anthropic", "research")
    assert not db.q("SELECT 1 FROM settings WHERE key IN ('ai_model','backup_model')") and config.get("codex_model") == "gpt-6.2-sol"
    # danh sách model lấy từ dịch vụ
    asked = []
    def get(url, timeout, params=None, headers=None):
        asked.append((url, (params or {}).get("after_id"))); rq = httpx.Request("GET", url)
        if "elevenlabs" in url or "/v1/models" in url and "xi-api-key" in headers:
            return httpx.Response(200, json=[{"model_id": "a", "name": "A", "can_do_text_to_speech": True, "languages": [{"language_id": "en"}]}, {"model_id": "b", "can_do_text_to_speech": False}], request=rq)
        if "x-api-key" in headers:
            last = params.get("after_id") == "m1"
            return httpx.Response(200, json={"data": [{"id": "m2" if last else "m1", "display_name": "M", "capabilities": {"effort": {"supported": True, "low": {"supported": True}, "max": {"supported": False}}}}], "has_more": not last, "last_id": "m1"}, request=rq)
        return httpx.Response(200, json={"data": [{"id": "text-embedding-3"}, {"id": "gpt-x"}]}, request=rq)
    monkeypatch.setattr(models.httpx, "get", get); models._kept.clear(); db.run("DELETE FROM accounts")
    with pytest.raises(ValueError, match="Thêm tài khoản"): models.offered("openai_model")
    config.put("openai_key", "k"); config.put("anthropic_key", "k"); config.put("elevenlabs_key", "k")
    r = models.offered("openai_model"); assert r["free"] and [(m["id"], m["other"]) for m in r["models"]] == [("gpt-x", False), ("text-embedding-3", True)]
    n = len(asked); models.offered("openai_model"); assert len(asked) == n; config.put("openai_base", "https://khac/v1"); models.offered("openai_model"); assert asked[-1][0] == "https://khac/v1/models"
    r = models.offered("claude_model", "key"); assert [m["id"] for m in r["models"]] == ["m1", "m2"] and r["models"][0]["efforts"] == ["low"] and not r["free"] and config.get("claude_auth") == "plan"
    assert models.offered("elevenlabs_model")["models"] == [{"id": "a", "name": "A", "note": "Không có Tiếng Việt"}]


def test_reads_the_gmail_of_a_channel(world, monkeypatch):
    from app import studio, youtube
    db.run("DELETE FROM channels"); youtube.register("UCgmail", "Kênh", "chrome:gm1"); cid = db.one("SELECT id FROM channels WHERE yt_id='UCgmail'")["id"]
    monkeypatch.setattr(tools, "who", lambda w, a=0: {"ok": False, "email": "", "plan": ""})
    assert tools.people()["google"] == {cid: ""}  # chưa có file thì để trống, không lỗi
    d = studio.profile_dir("gm1") / "Default"; d.mkdir(parents=True); (d / "Preferences").write_text(json.dumps({"account_info": [{"email": "a@example.com"}]}), encoding="utf-8")
    assert tools.people()["google"] == {cid: "a@example.com"}


def test_codex_uses_a_model_the_account_has(world, monkeypatch):
    from app import models
    monkeypatch.setitem(models.ASK, "codex_model", lambda: [{"id": "nho", "name": "Nhỏ"}]); models._kept.clear()
    config.put("codex_model", "lon"); assert ai.codex_model() == "nho" and config.get("codex_model") == "lon"
    config.put("codex_model", "nho"); assert ai.codex_model() == "nho"; config.put("codex_model", ""); assert ai.codex_model() == ""
    monkeypatch.setitem(models.ASK, "codex_model", lambda: []); models._kept.clear(); config.put("codex_model", "lon"); assert ai.codex_model() == "lon"
    models._kept.clear()
