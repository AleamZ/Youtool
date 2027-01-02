"""Signing in to Hyper3D's MCP server, against a stand-in with the same sign-in rules and a real MCP endpoint."""
import base64
import hashlib
import json
import socket
import threading
import time
from urllib.parse import parse_qs, urlparse

import pytest
import uvicorn
from fastapi import FastAPI, Form, Request
from fastapi.responses import JSONResponse
from mcp.server import MCPServer

from app import accounts, config, db, hyper
from test_review import web  # noqa: F401


@pytest.fixture
def h3d(world, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    U, st = f"http://127.0.0.1:{port}", {"good": set(), "n": 0, "refresh": None, "codes": {}, "gone": [], "calls": []}
    m = MCPServer("rodin")

    @m.tool()
    def make_model(prompt: str) -> str:
        """Create a 3D model"""
        st["calls"].append(prompt); return "x"
    inner = m.streamable_http_app(streamable_http_path="/")
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def life(_):
        async with m.session_manager.run():
            yield
    a = FastAPI(lifespan=life)

    @a.middleware("http")
    async def gate(rq: Request, go):
        if rq.url.path.startswith("/api/mcp") and rq.headers.get("authorization", "")[7:] not in st["good"]:
            return JSONResponse({"error": "invalid_token"}, 401)
        return await go(rq)

    def grant():
        st["n"] += 1; st["good"] = {f"tok-{st['n']}"}; st["refresh"] = f"ref-{st['n']}"
        return {"access_token": f"tok-{st['n']}", "refresh_token": st["refresh"], "expires_in": 3600, "token_type": "Bearer"}
    a.get("/.well-known/oauth-protected-resource/api/mcp")(lambda: {"resource": U + "/api/mcp", "authorization_servers": [U + "/grant"], "scopes_supported": ["rodin:generate", "rodin:read", "offline_access"]})
    a.get("/.well-known/oauth-authorization-server/grant")(lambda: {"issuer": U + "/grant", "authorization_endpoint": U + "/authorize", "token_endpoint": U + "/token", "registration_endpoint": U + "/register",
          "revocation_endpoint": U + "/revoke", "userinfo_endpoint": U + "/me", "code_challenge_methods_supported": ["S256"], "authorization_response_iss_parameter_supported": True})

    @a.post("/register")
    async def register(rq: Request):
        st["reg"] = await rq.json(); return {"client_id": "c1"}

    @a.post("/token")
    def token(grant_type: str = Form(), code: str = Form(""), code_verifier: str = Form(""), refresh_token: str = Form(""), client_id: str = Form(), resource: str = Form()):
        ok = client_id == "c1" and resource == U + "/api/mcp" and (refresh_token == st["refresh"] if grant_type == "refresh_token"
             else st["codes"].pop(code, None) == base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).rstrip(b"=").decode())
        return grant() if ok else JSONResponse({"error": "invalid_grant"}, 400)
    a.post("/revoke")(lambda token=Form(): st["gone"].append(token) or {})
    a.get("/me")(lambda: {"email": "chu@vi.du"})
    a.mount("/api/mcp", inner)
    srv = uvicorn.Server(uvicorn.Config(a, port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started: time.sleep(.02)
    monkeypatch.setattr(hyper, "URL", U + "/api/mcp/"); st["url"] = U
    monkeypatch.setattr(hyper, "_places", (lambda real: lambda: (monkeypatch.setattr(hyper, "URL", U + "/api/mcp"), real(), monkeypatch.setattr(hyper, "URL", U + "/api/mcp/"))[1])(hyper._places))
    yield st
    srv.should_exit = True


def begin(web, st):
    r = web.post("/api/hyper3d/login", headers={"host": "localhost:8080"}); assert r.status_code == 200, r.text
    q = {k: v[0] for k, v in parse_qs(urlparse(r.json()["url"]).query).items()}
    st["codes"]["ma"] = q["code_challenge"]
    return q


def back(web, **q):
    return web.get("/oauth/hyper3d", params=q, follow_redirects=False).headers["location"]


def test_sign_in_and_tools(h3d, web):
    q, iss = begin(web, h3d), h3d["url"] + "/grant"
    assert q["redirect_uri"] == "http://localhost:8080/oauth/hyper3d" == h3d["reg"]["redirect_uris"][0] and q["scope"] == "rodin:generate rodin:read offline_access" and q["resource"].endswith("/api/mcp")
    assert "=ok" in back(web, code="ma", state=q["state"], iss=iss)
    a = web.get("/api/accounts").json()["hyper3d_mcp"]; assert a[0]["name"] == "chu@vi.du" and a[0]["using"] and a[0]["tail"] == ""
    assert web.get("/api/hyper3d").json()["tools"] == [{"name": "make_model", "what": "Create a 3D model"}] and not h3d["calls"]
    shown = web.get("/api/state?channel=0").text + json.dumps(db.q("SELECT * FROM accounts")) + json.dumps(db.q("SELECT text FROM events")) + json.dumps(db.q("SELECT value FROM settings"))
    assert "tok-1" not in shown and "ref-1" not in shown and '"hyper3d":true' in shown.replace(" ", "")
    # hết giờ thì tự gia hạn, và giữ mã gia hạn mới
    x = a[0]["id"]
    def expire():
        r = accounts.of(x); db.update("accounts", x, secret=config.encrypt(json.dumps({**json.loads(config.decrypt(r["secret"])), "until": 0})))
    expire(); assert "1 công cụ" in web.post(f"/api/accounts/{x}/check").json()["text"]; expire(); hyper.look(accounts.of(x)); assert h3d["n"] == 3
    # Hyper3D huỷ phiên: báo đăng nhập lại, đăng nhập xong vẫn một dòng
    h3d["refresh"] = "khac"; expire(); r = web.post(f"/api/accounts/{x}/check"); assert r.status_code == 400 and "đăng nhập lại" in r.json()["detail"] and accounts.of(x)["state"] == "bad"
    q = begin(web, h3d); back(web, code="ma", state=q["state"], iss=iss); assert [(r["id"], r["state"]) for r in accounts.rows("hyper3d_mcp")] == [(x, "ok")]
    assert web.delete(f"/api/accounts/{x}").status_code == 200 and h3d["gone"] == [h3d["refresh"]] and web.get("/api/hyper3d").json()["tools"] == []


def test_refuses_wrong_answers(h3d, web):
    for bad in ({"state": "sai"}, {"iss": "https://ke.gian"}, {"iss": ""}, {"error": "access_denied", "code": ""}, {"code": "sai"}):
        q = begin(web, h3d)
        assert "=loi" in back(web, **{"code": "ma", "state": q["state"], "iss": h3d["url"] + "/grant", **bad})
    q = begin(web, h3d); back(web, code="ma", state=q["state"], iss=h3d["url"] + "/grant")
    assert "=loi" in back(web, code="ma", state=q["state"], iss=h3d["url"] + "/grant") and len(accounts.rows("hyper3d_mcp")) == 1  # mỗi lần đăng nhập chỉ dùng một lần
    r = web.post("/api/hyper3d/login", headers={"host": "192.168.1.5:8080"}); assert r.status_code == 400 and "localhost" in r.json()["detail"]
    assert web.post("/api/accounts", json={"service": "hyper3d_mcp", "key": "x"}).status_code == 400
