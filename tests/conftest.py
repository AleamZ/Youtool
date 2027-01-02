import base64, json, os, re, socket, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))


class Fake(BaseHTTPRequestHandler):
    """Stands in for Google and ElevenLabs."""
    s = {}

    def log_message(self, *a): pass

    def reply(self, code, body=None, **h):
        b = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        for k, v in h.items(): self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def go(self):
        s, u = Fake.s, urlparse(self.path)
        q, n = {k: v[0] for k, v in parse_qs(u.query).items()}, int(self.headers.get("Content-Length") or 0)
        who = self.headers.get("Authorization", "").removeprefix("Bearer at-")
        if u.path == "/token":
            f = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
            if s.get("revoked"): return self.reply(400, {"error": "invalid_grant"})
            name = f.get("code") or f["refresh_token"].removeprefix("rt-")
            return self.reply(200, {"access_token": "at-" + name, "refresh_token": "rt-" + name, "expires_in": 3600, "scope": "x/youtube.upload x/youtube.force-ssl"})
        if u.path.startswith("/session/"):
            sid = u.path.split("/")[-1]; ses = s["sessions"][sid]; cr = self.headers.get("Content-Range", "")
            if cr.startswith("bytes */"):
                if ses["id"]: return self.reply(200, s["videos"][ses["id"]])
                return self.reply(308, **({"Range": f"bytes=0-{len(ses['data'])-1}"} if ses["data"] else {}))
            if cr: assert int(re.match(r"bytes (\d+)", cr)[1]) == len(ses["data"])
            mode = s.pop("fail", "")
            if mode == "half":
                ses["data"] += self.rfile.read(n // 2); self.rfile.read(n - n // 2)
                return self.reply(503, {})
            ses["data"] += self.rfile.read(n)
            assert len(ses["data"]) == ses["size"]
            vid = f"vid{len(s['videos'])+1}"; ses["id"] = vid
            s["videos"][vid] = {"id": vid, "who": ses["who"], "parts": ses["part"], **ses["meta"]}
            return self.reply(503, {}) if mode == "lost" else self.reply(200, s["videos"][vid])
        body = self.rfile.read(n)
        if u.path == "/upload/youtube/v3/videos":
            if s.get("quota"): return self.reply(403, {"error": {"message": "q", "errors": [{"reason": "quotaExceeded"}]}})
            sid = str(len(s["sessions"]))
            s["sessions"][sid] = {"who": who, "meta": json.loads(body), "size": int(self.headers["X-Upload-Content-Length"]), "data": b"", "id": None, "part": q["part"]}
            return self.reply(200, {}, Location=f"http://{self.headers['Host']}/session/{sid}")
        if u.path == "/upload/youtube/v3/captions":
            s["captions"].append((who, json.loads(body.split(b"\r\n\r\n")[1].split(b"\r\n--")[0])["snippet"], body)); return self.reply(200, {})
        if u.path == "/upload/youtube/v3/thumbnails/set":
            s["thumbs"].append(q["videoId"]); return self.reply(200, {})
        if u.path == "/youtube/v3/channels":
            if self.command == "PUT": s["branding"] = json.loads(body); return self.reply(200, {})
            return self.reply(200, {"items": [{"id": "UC" + who, "snippet": {"title": "Kênh " + who}, "statistics": {"viewCount": "120", "subscriberCount": "7"},
                                               "brandingSettings": {"channel": {}}, "contentDetails": {"relatedPlaylists": {"uploads": "UU"}}}]})
        if u.path == "/youtube/v3/videos":
            return self.reply(200, {"items": [{"id": i, "statistics": {"viewCount": "50", "likeCount": "5"}, "status": s["videos"][i]["status"]} for i in q["id"].split(",") if i in s["videos"]]})
        if u.path == "/v1/voices":
            return self.reply(200, {"voices": [{"voice_id": "V" + x, "name": x, "labels": {"language": x}} for x in ("vi", "en", "es")]})
        if u.path.startswith("/v1/text-to-speech/"):
            d = json.loads(body); s["tts"].append((u.path.split("/")[3], d))
            t = d["text"]; dur = max(1.0, len(t) / 25)
            mp3 = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=f=300:d={dur}", "-f", "mp3", "-"], capture_output=True).stdout
            return self.reply(200, {"audio_base64": base64.b64encode(mp3).decode(), "alignment": {"characters": list(t), "character_start_times_seconds": [i * dur / len(t) for i in range(len(t))],
                                    "character_end_times_seconds": [(i + 1) * dur / len(t) for i in range(len(t))]}})
        self.reply(404, {"error": {"message": u.path}})

    do_GET = do_POST = do_PUT = go


srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"
os.environ.update(YOUTOOL_GOOGLE_API=BASE, YOUTOOL_GOOGLE_TOKEN=BASE + "/token", YOUTOOL_ELEVENLABS_API=BASE, YOUTOOL_ENGINE="0", YOUTOOL_PASSWORD="mat-khau-thu-1", NO_PROXY="127.0.0.1,localhost")


@pytest.fixture
def world(tmp_path):
    from app import config, db, youtube
    db.DATA = tmp_path
    youtube._cache.clear()
    Fake.s = {"sessions": {}, "videos": {}, "captions": [], "thumbs": [], "tts": []}
    config.bootstrap()
    config.put("paused", False); config.put("comic_first", False)  # truyện tranh có bài kiểm tra riêng
    return Fake.s
