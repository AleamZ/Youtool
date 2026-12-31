"""YouTube over its official API: sign-in, resumable upload, captions, thumbnails, statistics."""
import base64
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

from . import config, db

API = os.environ.get("YOUTOOL_GOOGLE_API", "https://www.googleapis.com")
TOKEN = os.environ.get("YOUTOOL_GOOGLE_TOKEN", "https://oauth2.googleapis.com/token")
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.force-ssl"]


class YTError(Exception):
    def __init__(self, msg, status=0, reason=""):
        super().__init__(msg)
        self.status, self.reason = status, reason


class NeedLogin(YTError):
    pass


class QuotaWait(YTError):
    def __init__(self, msg, status=0, reason="", wait=3 * 3600):
        super().__init__(msg, status, reason)
        self.wait = wait


class Held(YTError):
    """The outcome of a post is unknown: only the owner can decide, never a retry."""


def load_client(text: str) -> None:
    """Take the JSON file Google gives for an OAuth client. Done once by whoever runs the tool, never by each user."""
    d = db.loads(text, None)
    kind = next((k for k in ("installed", "web") if isinstance(d, dict) and isinstance(d.get(k), dict)), None)
    if not kind or not str(d[kind].get("client_id", "")).endswith(".apps.googleusercontent.com"):
        raise YTError("Đây không phải file OAuth client của Google. Hãy tải lại file JSON trong mục Clients.")
    c = d[kind]
    if kind == "web" and redirect_uri() not in c.get("redirect_uris", []):
        raise YTError(f"OAuth client loại Web chưa có đường dẫn {redirect_uri()}. Hãy thêm vào, hoặc tạo client loại Desktop app.")
    config.put("google_client_id", c["client_id"])
    config.put("google_client_secret", c.get("client_secret", ""))
    config.put("google_client_type", "desktop" if kind == "installed" else "web")
    db.log("Đã thiết lập ứng dụng Google")


def redirect_uri(host: str = "") -> str:
    """Google only accepts HTTPS domains or this same computer. From anywhere else the owner copies the final link back."""
    base = os.environ.get("YOUTOOL_PUBLIC_URL", "").rstrip("/")
    if base.startswith("https://") and config.get("google_client_type") == "web":
        return base + "/oauth/callback"
    if config.get("google_client_type") == "desktop" and is_local(host):  # loại Desktop nhận mọi cổng trên chính máy này
        return f"http://{host}/oauth/callback"
    return "http://localhost:8080/oauth/callback"


def is_local(host: str) -> bool:
    return re.fullmatch(r"(localhost|127\.0\.0\.1)(:\d{1,5})?", host) is not None


def needs_paste(host: str) -> bool:
    """True when Google's last page can't come back to the browser by itself."""
    return not redirect_uri(host).startswith("https://") and not is_local(host)


def auth_url(host: str = "") -> str:
    if not config.get("google_client_id"):
        raise YTError("Chưa thiết lập ứng dụng Google. Người cài YouTool cần làm bước này một lần.")
    state, verifier, back = secrets.token_urlsafe(24), secrets.token_urlsafe(48), redirect_uri(host)
    config.put("oauth_pending", {"state": state, "verifier": verifier, "ts": time.time(), "redirect": back})
    ch = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return AUTH + "?" + urlencode({"client_id": config.get("google_client_id"), "redirect_uri": back, "response_type": "code",
                                   "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent select_account", "state": state,
                                   "code_challenge": ch, "code_challenge_method": "S256"})


def finish_login(code: str, state: str) -> dict:
    p = config.get("oauth_pending") or {}
    if not p or not secrets.compare_digest(p["state"], state or "") or time.time() - p["ts"] > 1800:
        raise YTError("Phiên đăng nhập đã hết hạn, hãy bấm đăng nhập lại")
    config.put("oauth_pending", None)
    r = httpx.post(TOKEN, timeout=30, data={"client_id": config.get("google_client_id"), "client_secret": config.get("google_client_secret"),
                                            "code": code, "code_verifier": p["verifier"], "grant_type": "authorization_code", "redirect_uri": p["redirect"]})
    d = r.json()
    if r.status_code >= 400 or "refresh_token" not in d:
        raise YTError(f"Google không cấp quyền: {d.get('error_description') or d.get('error') or 'thiếu refresh token'}")
    if "youtube.force-ssl" not in d.get("scope", "") or "youtube.upload" not in d.get("scope", ""):
        raise YTError("Bạn chưa tích đủ quyền trên màn hình Google. Hãy đăng nhập lại và tích tất cả các ô.")
    me = _json("GET", "/youtube/v3/channels", d["access_token"], params={"part": "snippet", "mine": "true"})
    if not me.get("items"):
        raise YTError("Tài khoản này chưa có kênh YouTube. Hãy tạo kênh tại youtube.com/create_channel rồi đăng nhập lại.")
    it = me["items"][0]
    return register(it["id"], it["snippet"]["title"], config.encrypt(d["refresh_token"]))


def register(yt_id: str, title: str, tok: str) -> dict:
    """Save a connected channel, new or signed in again."""
    old = db.one("SELECT id FROM channels WHERE yt_id=?", yt_id)
    if old:
        cid = old["id"]
        db.update("channels", cid, token=tok, status="ok", title=title)
        _cache.pop(cid, None)
        # đăng nhập lại thì các việc bị dừng vì mất quyền được chạy tiếp
        db.run("UPDATE jobs SET status='queued', run_at=?, attempts=0 WHERE kind='publish' AND status='failed' AND ref IN(SELECT id FROM outputs WHERE channel_id=?)",
               time.time(), cid)
    else:
        first = not db.one("SELECT 1 FROM channels")
        used = {c["language"] for c in db.q("SELECT language FROM channels")}
        lang = next((x for x in config.get("languages") if x not in used), "") if not first else config.get("languages")[0]
        cid = db.insert("channels", yt_id=yt_id, title=title, token=tok, language=lang, is_main=int(first))
    db.log(f"Đã kết nối kênh {title}")
    return db.one("SELECT id,title,language,is_main FROM channels WHERE id=?", cid)


_cache: dict[int, tuple[str, float]] = {}


def access(cid: int) -> str:
    tok = _cache.get(cid)
    if tok and tok[1] > time.time() + 120:
        return tok[0]
    ch = db.one("SELECT * FROM channels WHERE id=?", cid)
    if not ch:
        raise NeedLogin("Kênh không còn được kết nối")
    r = httpx.post(TOKEN, timeout=30, data={"client_id": config.get("google_client_id"), "client_secret": config.get("google_client_secret"),
                                            "refresh_token": config.decrypt(ch["token"]), "grant_type": "refresh_token"})
    d = r.json()
    if r.status_code >= 400:
        if d.get("error") in ("invalid_grant", "invalid_client", "unauthorized_client"):
            db.update("channels", cid, status="need_login")
            raise NeedLogin(f"Kênh {ch['title']} cần đăng nhập Google lại ({d.get('error')})")
        raise YTError(f"Google trả lỗi {r.status_code}", r.status_code)
    _cache[cid] = (d["access_token"], time.time() + d.get("expires_in", 3600))
    return d["access_token"]


def _raise(r: httpx.Response):
    try:
        e = r.json()["error"]
        reason, msg = (e.get("errors") or [{}])[0].get("reason", ""), e.get("message", "")
    except (ValueError, KeyError, TypeError, AttributeError):
        reason, msg = "", r.text[:200]
    text = f"YouTube trả lỗi {r.status_code} {reason}: {msg[:200]}"
    if reason in ("quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded", "rateLimitExceeded"):
        raise QuotaWait(text, r.status_code, reason)
    if r.status_code == 401:
        raise NeedLogin(text, 401, reason)
    raise YTError(text, r.status_code, reason)


def _json(method, path, token, **kw) -> dict:
    kw.setdefault("timeout", 60)
    r = httpx.request(method, API + path, headers={"Authorization": f"Bearer {token}", **kw.pop("headers", {})}, **kw)
    if r.status_code >= 400:
        _raise(r)
    return r.json() if r.content else {}


def _clean(s: str, n: int) -> str:
    return s.replace("<", "‹").replace(">", "›").strip()[:n]


def _desc(s: str) -> str:
    """YouTube limits descriptions to 5000 bytes, not characters."""
    return _clean(s, 5000).encode()[:4900].decode(errors="ignore")


def _lang(code: str) -> str:
    return {"zh": "zh-CN"}.get(code, code)


def _tags(tags) -> list[str]:
    out, total = [], 0
    for t in tags:
        t = _clean(str(t), 60).replace(",", " ")
        total += len(t) + 3
        if t and total <= 480:
            out.append(t)
    return out


def upload(out: dict, video: dict, script: dict, localizations: dict) -> dict:
    """Upload one file. The session address is saved first, so a crash resumes instead of posting twice."""
    if (out["upload_url"] or "").startswith("studio:"):
        raise Held("Lần đăng trước qua Chrome dừng giữa chừng. Hãy kiểm tra bản nháp trong YouTube Studio.")
    token, path = access(out["channel_id"]), Path(out["video_path"])
    size = path.stat().st_size
    url, start = out["upload_url"], 0
    if url:
        r = httpx.put(url, headers={"Authorization": f"Bearer {token}", "Content-Range": f"bytes */{size}"}, timeout=60)
        if r.status_code in (200, 201):
            return r.json()
        if r.status_code == 308:
            start = int(r.headers["range"].split("-")[1]) + 1 if r.headers.get("range") else 0
        elif r.status_code in (404, 410):
            # Phiên cũ mất: có thể video đã lên. Tìm lại trước khi mở phiên mới.
            found = find_recent(out["channel_id"], out["title"], video["created"])
            if found:
                return found
            url = None
        else:
            _raise(r)
    if not url:
        body = {"snippet": {"title": _clean(out["title"], 100), "description": _desc(out["description"]), "tags": _tags(json.loads(out["tags"])),
                            "categoryId": "27", "defaultLanguage": _lang(out["language"]), "defaultAudioLanguage": _lang(out["language"])},
                "status": {"privacyStatus": config.get("privacy"), "selfDeclaredMadeForKids": False, "containsSyntheticMedia": bool(script.get("realistic_ai"))},
                "paidProductPlacementDetails": {"hasPaidProductPlacement": False}}
        part = "snippet,status,paidProductPlacementDetails"
        if localizations:
            body["localizations"] = {_lang(k): {"title": _clean(v["title"], 100), "description": _desc(v["description"])} for k, v in localizations.items()}
            part += ",localizations"
        r = httpx.post(API + "/upload/youtube/v3/videos", params={"uploadType": "resumable", "part": part}, json=body, timeout=60,
                       headers={"Authorization": f"Bearer {token}", "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
        if r.status_code >= 400:
            _raise(r)
        url, start = r.headers["location"], 0
        db.update("outputs", out["id"], upload_url=url, status="uploading")

    def chunks():
        with open(path, "rb") as f:
            f.seek(start)
            while b := f.read(1 << 20):
                yield b
    h = {"Authorization": f"Bearer {token}", "Content-Length": str(size - start), "Content-Type": "video/mp4"}
    if start:
        h["Content-Range"] = f"bytes {start}-{size - 1}/{size}"
    r = httpx.put(url, content=chunks(), headers=h, timeout=httpx.Timeout(60, write=600, read=600))
    if r.status_code not in (200, 201):
        _raise(r)
    return r.json()


def find_recent(cid: int, title: str, since: float) -> dict | None:
    token = access(cid)
    ch = _json("GET", "/youtube/v3/channels", token, params={"part": "contentDetails", "mine": "true"})
    pl = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    items = _json("GET", "/youtube/v3/playlistItems", token, params={"part": "snippet", "playlistId": pl, "maxResults": 20}).get("items", [])
    ids = [i["snippet"]["resourceId"]["videoId"] for i in items if i["snippet"]["title"] == _clean(title, 100)
           and i["snippet"]["publishedAt"] >= time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since))]
    got = _json("GET", "/youtube/v3/videos", token, params={"part": "id,status", "id": ids[0]}).get("items") if ids else None
    return got[0] if got else None


def set_thumbnail(cid, yt_id, path) -> None:
    _json("POST", "/upload/youtube/v3/thumbnails/set", access(cid), params={"videoId": yt_id, "uploadType": "media"},
          content=Path(path).read_bytes(), headers={"Content-Type": "image/jpeg"}, timeout=120)


def add_captions(cid, yt_id, lang, path) -> None:
    b = secrets.token_hex(12)
    meta = json.dumps({"snippet": {"videoId": yt_id, "language": _lang(lang), "name": "", "isDraft": False}})
    body = (f"--{b}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n--{b}\r\nContent-Type: application/octet-stream\r\n\r\n"
            ).encode() + Path(path).read_bytes() + f"\r\n--{b}--\r\n".encode()
    try:
        _json("POST", "/upload/youtube/v3/captions", access(cid), params={"uploadType": "multipart", "part": "snippet"}, content=body,
              headers={"Content-Type": f"multipart/related; boundary={b}"}, timeout=120)
    except YTError as e:
        if e.reason != "captionExists":
            raise


def set_channel_info(cid, description, keywords, lang) -> None:
    """Fill in the channel description only when the owner left it empty."""
    token = access(cid)
    it = _json("GET", "/youtube/v3/channels", token, params={"part": "brandingSettings", "mine": "true"})["items"][0]
    ch = it.get("brandingSettings", {}).get("channel", {})
    if ch.get("description"):
        return
    ch["description"] = _clean(description, 950)
    ch["keywords"] = " ".join(f'"{_clean(k, 30)}"' for k in keywords[:10])
    ch.setdefault("defaultLanguage", _lang(lang))
    _json("PUT", "/youtube/v3/channels", token, params={"part": "brandingSettings"}, json={"id": it["id"], "brandingSettings": {"channel": ch}})


def channel_stats(cid) -> dict:
    s = _json("GET", "/youtube/v3/channels", access(cid), params={"part": "statistics", "mine": "true"})["items"][0]["statistics"]
    return {"views": int(s.get("viewCount", 0)), "subscribers": int(s.get("subscriberCount", 0))}


def video_stats(cid, ids: list[str]) -> dict[str, dict]:
    out = {}
    for i in range(0, len(ids), 50):
        for v in _json("GET", "/youtube/v3/videos", access(cid), params={"part": "statistics,status", "id": ",".join(ids[i:i + 50])}).get("items", []):
            s = v.get("statistics", {})
            out[v["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)), "comments": int(s.get("commentCount", 0)),
                            "privacy": v.get("status", {}).get("privacyStatus")}
    return out
