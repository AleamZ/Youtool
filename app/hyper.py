"""Hyper3D over its own MCP server. The owner signs in on Hyper3D's page (OAuth), so there is no API key to copy; what it makes is paid
from the workspace the owner picks there. Signing in and listing tools cost nothing."""
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
from urllib.parse import urlencode, urlparse

import httpx

from . import accounts, config, db

URL = os.environ.get("YOUTOOL_HYPER3D_MCP", "https://api.hyper3d.com/api/mcp")
SERVICE = "hyper3d_mcp"
SCOPES = ("rodin:generate", "rodin:read", "account:read", "offline_access")
BACK = "/oauth/hyper3d"
_renew = threading.Lock()


class HyperError(ValueError):
    pass


def _json(method, url, **kw) -> dict:
    r = httpx.request(method, url, timeout=30, **kw)
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400 or not isinstance(d, dict):
        why = d.get("error_description") or d.get("error") or d.get("message") if isinstance(d, dict) else ""
        e = HyperError(f"Hyper3D trả lỗi {r.status_code}" + (f": {str(why)[:200]}" if why else ""))
        e.code = d.get("error") if isinstance(d, dict) else None
        raise e
    return d


def _places() -> dict:
    """Where Hyper3D signs people in, as its server describes it."""
    u = urlparse(URL)
    res = _json("GET", f"{u.scheme}://{u.netloc}/.well-known/oauth-protected-resource{u.path}")
    a = urlparse(res["authorization_servers"][0])
    m = _json("GET", f"{a.scheme}://{a.netloc}/.well-known/oauth-authorization-server{a.path.rstrip('/')}")
    for k in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if urlparse(m.get(k) or "").scheme != u.scheme:  # bản thật là https, địa chỉ khác thì không gửi mã đăng nhập tới
            raise HyperError("Hyper3D đưa địa chỉ đăng nhập không an toàn")
    if "S256" not in m.get("code_challenge_methods_supported", []):
        raise HyperError("Máy chủ Hyper3D không hỗ trợ cách đăng nhập an toàn mà YouTool dùng")
    offered = res.get("scopes_supported") or SCOPES
    return {**m, "resource": res.get("resource") or URL, "scope": " ".join(s for s in SCOPES if s in offered)}


def login_url(host: str) -> str:
    """Start a sign-in and return Hyper3D's page for it."""
    base = os.environ.get("YOUTOOL_PUBLIC_URL", "").rstrip("/")
    if not base.startswith("https://"):
        if not re.fullmatch(r"(localhost|127\.0\.0\.1)(:\d{1,5})?", host):
            raise HyperError("Hãy mở YouTool bằng địa chỉ localhost trên chính máy đang chạy nó rồi bấm đăng nhập lại")
        base = "http://" + host
    m, back = _places(), base + BACK
    reg = _json("POST", m["registration_endpoint"], json={"client_name": "YouTool", "redirect_uris": [back], "grant_types": ["authorization_code", "refresh_token"],
                                                        "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": m["scope"]})
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    config.put("hyper3d_pending", {"state": state, "verifier": config.encrypt(verifier), "ts": time.time(), "back": back, "client": reg["client_id"], "iss": m["issuer"],
                                   "iss_sent": bool(m.get("authorization_response_iss_parameter_supported")), "token": m["token_endpoint"], "revoke": m.get("revocation_endpoint"),
                                   "who": m.get("userinfo_endpoint"), "resource": m["resource"]})
    ask = {"response_type": "code", "client_id": reg["client_id"], "redirect_uri": back, "scope": m["scope"], "state": state, "resource": m["resource"],
           "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(), "code_challenge_method": "S256"}
    return m["authorization_endpoint"] + ("&" if "?" in m["authorization_endpoint"] else "?") + urlencode(ask)


def finish(code: str, state: str, iss: str = "") -> dict:
    """Hyper3D sent the owner back with a one-time code. Returns the account."""
    p = config.get("hyper3d_pending") or {}
    if not p or not secrets.compare_digest(p["state"], state or "") or time.time() - p["ts"] > 1800:
        raise HyperError("Phiên đăng nhập Hyper3D đã hết hạn, hãy bấm đăng nhập lại")
    config.put("hyper3d_pending", None)
    if (iss or p["iss_sent"]) and iss != p["iss"]:
        raise HyperError("Câu trả lời không đến từ Hyper3D, hãy bấm đăng nhập lại")
    t = _json("POST", p["token"], data={"grant_type": "authorization_code", "code": code, "redirect_uri": p["back"], "client_id": p["client"],
                                        "code_verifier": config.decrypt(p["verifier"]), "resource": p["resource"]})
    keep = {**{k: p[k] for k in ("client", "token", "revoke", "resource")}, **_kept(t)}
    who = _who(p["who"], keep["access"])
    old = next((a for a in accounts.rows(SERVICE) if who and a["name"] == who or a["state"] == "bad"), None)
    if old:  # đăng nhập lại thì thay phiên cũ chứ không thêm dòng
        db.update("accounts", old["id"], secret=config.encrypt(json.dumps(keep)), state="ok", until=None, error="", name=who or old["name"])
        return accounts.of(old["id"])
    n = len(accounts.rows(SERVICE))
    return accounts.of(db.insert("accounts", service=SERVICE, name=who or f"Tài khoản {n + 1}", secret=config.encrypt(json.dumps(keep)), position=n))


def _kept(t, old="") -> dict:
    if not t.get("access_token"):
        raise HyperError("Hyper3D không trả về phiên đăng nhập")
    return {"access": t["access_token"], "refresh": t.get("refresh_token") or old, "until": time.time() + float(t.get("expires_in") or 3600)}


def _who(url, token) -> str:
    try:
        d = _json("GET", url, headers={"Authorization": f"Bearer {token}"}) if url else {}
    except (HyperError, httpx.HTTPError):
        return ""
    return str(d.get("email") or d.get("name") or d.get("preferred_username") or "")[:60]


def _token(a) -> str:
    """A token that still works, renewed when it is about to run out."""
    with _renew:  # mã gia hạn chỉ dùng được một lần
        a = accounts.of(a["id"])
        t = json.loads(config.decrypt(a["secret"]))
        if t["until"] > time.time() + 60:
            return t["access"]
        if t["refresh"]:
            try:
                new = _json("POST", t["token"], data={"grant_type": "refresh_token", "refresh_token": t["refresh"], "client_id": t["client"], "resource": t["resource"]})
                t |= _kept(new, t["refresh"])
                db.update("accounts", a["id"], secret=config.encrypt(json.dumps(t)))
                return t["access"]
            except HyperError as e:
                if e.code not in ("invalid_grant", "invalid_client"):
                    raise
        accounts.mark(a, "bad", "Phiên đăng nhập Hyper3D đã hết")
        raise HyperError("Phiên đăng nhập Hyper3D đã hết. Mở Cài đặt > Dựng video > Hyper3D để đăng nhập lại")


def _talk(a, do):
    """One short conversation with the MCP server."""
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    async def go():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=120) as h:
            async with Client(streamable_http_client(URL, http_client=h)) as c:
                return await do(c)
    token = _token(a)
    try:
        return asyncio.run(go())
    except Exception as e:
        while isinstance(e, BaseExceptionGroup):
            e = e.exceptions[0]
        raise HyperError(f"Không nói chuyện được với máy chủ MCP của Hyper3D: {str(e).replace(token, '…')[:200] or type(e).__name__}") from None


def _file():
    return db.DATA / "hyper3d-tools.json"


def look(a) -> list[dict]:
    """Ask the server which tools it has, and remember them for the page."""
    async def do(c):
        out, cur = [], None
        for _ in range(20):
            r = await c.list_tools(cursor=cur, cache_mode="bypass")
            out += [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in r.tools]
            cur = r.next_cursor
            if not cur:
                break
        return out
    got = _talk(a, do)
    _file().write_text(json.dumps(got, ensure_ascii=False, indent=1), encoding="utf-8")
    return got


def check(a) -> str:
    got = look(a)
    return f"Kết nối tốt, Hyper3D có {len(got)} công cụ"


def known() -> list[dict]:
    """The tools seen last time, for the page."""
    if not accounts.rows(SERVICE) or not _file().exists():
        return []
    return [{"name": t["name"], "what": str(t.get("description") or t.get("title") or "")[:300]} for t in json.loads(_file().read_text(encoding="utf-8"))]


def forget(a):
    """Tell Hyper3D the session is over. Removing it here goes on even when that fails."""
    try:
        t = json.loads(config.decrypt(a["secret"]))
        if t.get("revoke"):
            _json("POST", t["revoke"], data={"token": t["refresh"] or t["access"], "client_id": t["client"]})
    except (HyperError, httpx.HTTPError, RuntimeError, ValueError):
        pass
