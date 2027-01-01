"""Runs the real Claude Agent and Codex programs against stand-in servers. No key or sign-in is needed."""
import json, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import ai, config, login, main

ANSWER = json.dumps({"ok": True})


class AI(BaseHTTPRequestHandler):
    seen = []
    def log_message(self, *a): pass
    def do_GET(self): self.send_error(404)
    do_HEAD = do_GET

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = self.path.split("?")[0]
        if not path.endswith(("/messages", "/responses")): return self.send_error(404)
        try: body = json.loads(raw)
        except ValueError: return self.send_error(400)
        AI.seen.append((path, dict(self.headers), body))
        if self.headers.get("x-api-key") == "bad" or self.headers.get("authorization") == "Bearer bad":
            b = json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "invalid key"}}).encode()
            self.send_response(401); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers()
            return self.wfile.write(b)
        ev = self.claude(body) if path.endswith("/messages") else self.codex(body)
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        for e in ev: self.wfile.write(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode())
        self.close_connection = True

    def claude(self, body):
        done = any(isinstance(m["content"], list) and any(c.get("type") == "tool_result" for c in m["content"]) for m in body["messages"])
        want = any(t.get("name") == "StructuredOutput" for t in body.get("tools", [])) and not done
        if want: block, delta = {"type": "tool_use", "id": "toolu_1", "name": "StructuredOutput", "input": {}}, {"type": "input_json_delta", "partial_json": ANSWER}
        else: block, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": "Dữ kiện: https://example.org"}
        yield {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": body["model"], "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 100, "output_tokens": 0}}}
        yield {"type": "content_block_start", "index": 0, "content_block": block}
        yield {"type": "content_block_delta", "index": 0, "delta": delta}
        yield {"type": "content_block_stop", "index": 0}
        yield {"type": "message_delta", "delta": {"stop_reason": "tool_use" if want else "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 10}}
        yield {"type": "message_stop"}

    def codex(self, body):
        text = ANSWER if (body.get("text") or {}).get("format") else "Dữ kiện: https://example.org"
        item = {"type": "message", "id": "i", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": text, "annotations": []}]}
        yield {"type": "response.created", "response": {"id": "r"}}
        yield {"type": "response.output_item.done", "output_index": 0, "item": item}
        yield {"type": "response.completed", "response": {"id": "r", "output": [item], "usage": {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 400}, "output_tokens": 100, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 1100}}}


real = ai.codex_path


@pytest.fixture
def agents(world, tmp_path, monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), AI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    AI.seen, url = [], f"http://127.0.0.1:{srv.server_port}"
    def wrap(name, body):
        p = tmp_path / name; p.write_text("#!/bin/sh\n" + body); p.chmod(0o755)
        monkeypatch.setattr(ai, name + "_path", lambda: str(p))
    wrap("claude", f'export ANTHROPIC_BASE_URL={url} CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1\nenv > {tmp_path}/env\nexec "{ai.claude_path()}" "$@"\n')
    wrap("codex", f'env > {tmp_path}/env\ncmd=$1; shift\nexec "{ai.codex_path()}" "$cmd" -c openai_base_url={url}/v1 "$@"\n')
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "home")); monkeypatch.setenv("CODEX_HOME", str(tmp_path / "home"))
    for k in ("YOUTOOL_PASSWORD", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"): monkeypatch.setenv(k, "bi-mat-cua-may")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1"); monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield tmp_path
    srv.shutdown()


def tools(body): return [t["name"] for t in body.get("tools", []) if t["name"] != "DeferredToolPlaceholder"]
def codex_has(body, name): return "tools: { " + name + "(" in json.dumps(body["input"])  # Codex mô tả công cụ ngay trong lời nhắc


def test_claude_agent(agents):
    config.put("ai_provider", "claude_agent"); config.put("claude_auth", "key"); config.put("anthropic_key", "sk-dung")
    assert ai.test().startswith("Kết nối tốt")
    _, h, body = AI.seen[0]
    assert {k.lower(): v for k, v in h.items()}["x-api-key"] == "sk-dung" and body["model"].startswith("claude-opus-5-6") and tools(body) == ["StructuredOutput"]
    assert "bi-mat-cua-may" not in (agents / "env").read_text() and ai.used("ai")["usd"] > 0
    AI.seen.clear()
    assert "example.org" in ai.research("mực") and tools(AI.seen[0][2]) == ["WebSearch"]
    config.put("anthropic_key", "bad")
    with pytest.raises(ai.AIError, match="API key không dùng được"): ai.test()
    config.put("claude_auth", "plan")  # chưa đăng nhập: báo lỗi, không lén dùng key đã lưu
    AI.seen.clear()
    with pytest.raises(ai.AIError, match="app.login claude"): ai.test()
    assert not AI.seen


def test_codex(agents, monkeypatch):
    config.put("ai_provider", "codex"); config.put("codex_auth", "key"); config.put("codex_key", "sk-dung")
    assert ai.test().startswith("Kết nối tốt")
    _, h, body = AI.seen[0]
    assert {k.lower(): v for k, v in h.items()}["authorization"] == "Bearer sk-dung" and body["model"] == "gpt-6.2-sol"
    assert body["text"]["format"]["strict"] is True and codex_has(body, "apply_patch") and not codex_has(body, "exec_command") and not codex_has(body, "web__run")
    assert "bi-mat-cua-may" not in (agents / "env").read_text()
    assert abs(ai.used("ai")["usd"] - (600 * 2 + 400 * .1 + 100 * 10) / 1e6) < 1e-9
    AI.seen.clear()
    assert "example.org" in ai.research("mực") and codex_has(AI.seen[0][2], "web__run") and not codex_has(AI.seen[0][2], "exec_command")
    config.put("codex_key", "bad")
    with pytest.raises(ai.AIError, match="API key không dùng được"): ai.test()
    monkeypatch.setattr(ai, "codex_path", real)  # chưa đăng nhập: báo lỗi, không lén dùng key đã lưu
    config.put("codex_auth", "plan")
    with pytest.raises(ai.AIError, match="app.login codex"): ai.test()


def test_settings_and_login(agents, monkeypatch):
    config.put("ai_provider", "claude_cli"); config.bootstrap()
    assert config.get("ai_provider") == "claude_agent" and config.get("claude_auth") == "plan"
    with TestClient(main.app) as c:
        c.headers["X-YouTool"] = "1"
        assert c.post("/api/ai/test").status_code == 401
        c.post("/api/login", json={"password": "mat-khau-thu-1"})
        assert c.post("/api/settings", json={"ai_provider": "codex", "codex_auth": "key", "codex_key": "sk-dung"}).status_code == 200
        assert c.get("/api/state").json()["settings"]["codex_key"] is True
        assert "Kết nối tốt" in c.post("/api/ai/test").json()["text"]
        c.post("/api/settings", json={"ai_provider": "demo"})
        assert c.post("/api/ai/test").status_code == 400
        assert c.post("/api/settings", json={"codex_auth": "x"}).status_code == 400
    assert login.main([]) == 2


def test_pictures(agents, tmp_path):
    """A picture given to either program reaches the model as a picture."""
    from PIL import Image
    f = tmp_path / "a.jpg"; Image.new("RGB", (64, 48), "red").save(f)
    config.put("claude_auth", "key"); config.put("anthropic_key", "sk-dung"); config.put("codex_auth", "key"); config.put("codex_key", "sk-dung")
    for p in ("claude_agent", "codex"):
        AI.seen.clear(); config.put("ai_provider", p)
        assert ai.ask(ai.Ping, "s", "xem ảnh 7", "ảnh", [f]).ok
        body = json.dumps(next(b for _, _, b in AI.seen if "xem " in json.dumps(b, ensure_ascii=False)), ensure_ascii=False)
        assert ("image/jpeg" in body or "data:image" in body) and "xem ảnh 7" in body, p
