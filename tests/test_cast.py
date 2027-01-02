"""The character page and trial shots."""
import json
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import acting, cast, config, db, local, main, project, voice
from test_acting import sea  # noqa: F401


def done():
    for _ in range(300):
        if not cast.state["do"]: return cast.state
        time.sleep(.1)
    raise AssertionError("không xong")


def test_character_page(sea, monkeypatch):
    pid, asked, job = sea
    def blender(spec, _):
        for m in spec["models"]:
            for i in range(4): Image.new("RGB", (1000, 1000), "pink").save(f"{m['out']}.{i}.jpg")
            open(m["out"], "w").write(json.dumps({"size": [.5, 1.0, .4]})); runs.append(1)
    runs = []; monkeypatch.setattr(local, "_blender", blender); monkeypatch.setattr(local, "_spec", lambda x, f, out: {"out": str(out)}); monkeypatch.setattr(main.ai, "used", main.ai.used)
    with TestClient(main.web) as c:
        main.web.dependency_overrides[main.OWNER[0].dependency] = lambda: None
        u = f"/api/projects/{pid}"
        try:
            db.insert("files", id=9, project_id=pid, folder_id=1, rel="A/cua.fbx", kind="model", size=1, mtime=1, state="seen")
            assert [x["id"] for x in c.get(u + "/cast").json()["items"]] == [1, 2]
            H = {"X-YouTool": "1"}
            assert c.post(u + "/cast/9/add", json={}, headers=H).status_code == 200 and 9 in [a["id"] for a in acting.actors(pid)]
            c.post(u + "/cast/9/drop", json={}, headers=H); assert 9 not in [a["id"] for a in acting.actors(pid)]
            assert c.put(u + "/cast/1/shape", json={"front": 1, "body": "human", "waist": .4, "neck": .7, "neckX": 0, "head": .2, "eyes": [], "mouth": []}, headers=H).status_code == 400  # chưa chụp
            c.post(u + "/cast/1/look", json={}, headers=H); assert not done()["error"] and c.get(u + "/cast/1/side/2").status_code == 200 and c.get(u + "/cast").json()["items"][0]["size"] == [.5, 1.0, .4]
            b = {"front": 1, "body": "human", "waist": .4, "neck": .7, "neckX": 0, "head": .2, "eyes": [.1, .8, .03, .04, -.1, .8, .03, .04], "mouth": [0, .72, .03]}
            assert c.put(u + "/cast/1/shape", json=b, headers=H).status_code == 200; n = len(asked); r = acting.rig(pid, 1)
            assert r["size"] == [.4, 1.0, .5] and r["mouth"] == [0, .72, .03] and len(asked) == n and db.one("SELECT turn FROM files WHERE id=1")["turn"] == 90
            assert c.put(u + "/cast/1/shape", json={**b, "eyes": [1, 2]}, headers=H).status_code == 400 and c.put(u + "/cast/1/shape", json={**b, "neck": .3}, headers=H).status_code == 400
            c.post(u + "/cast/1/read", json={}, headers=H); assert not done()["error"] and acting.rig(pid, 1)["front"] == 2 and len(runs) == 1  # AI đọc lại, dùng lại hình đã chụp
            config.put("elevenlabs_key", "k"); config.put("voices", {"vi": "TELL"}); said = []
            assert c.put(u + "/cast/1/voice", json={"lang": "vi", "id": "MINE", "pitch": 1.1}, headers=H).status_code == 200
            def broken(): raise voice.VoiceError("x")
            monkeypatch.setattr(voice, "list_voices", broken)
            s = {"scenes": [{"act": {"speaker": "G", "cast": [{"name": "G", "model": 1, "voice": "girl"}]}}]}
            assert voice.casting(s, "vi", pid) == {"G": {"id": "MINE", "pitch": 1.1}}  # khoá không xem được danh sách vẫn giữ giọng đã chọn
            def speak(text, lang, out, previous="", who=None): said.append(who); cast.media.ff("-f", "lavfi", "-i", "sine=d=1", out); return [(0, 1, text)]
            monkeypatch.setattr(voice, "speak", speak)
            f = c.post(u + "/cast/1/say", json={"lang": "vi", "id": "A", "pitch": 1.2, "text": "Chào"}, headers=H).json()["file"]; assert said == [{"id": "A", "pitch": 1.2}] and c.get(f"{u}/sample/{f}").status_code == 200
            # quay thử, khi YouTool đang tạm dừng
            config.put("paused", True); monkeypatch.setattr(cast, "KEEP", 1); monkeypatch.setattr(local, "glbs", lambda *a: None)
            g = db.DATA / "models" / "x.glb"; g.parent.mkdir(exist_ok=True); g.write_bytes(b"x"); g.with_suffix(".act2.bin").write_bytes(b"x"); g.with_suffix(".bin").write_bytes(b"x"); monkeypatch.setattr(local, "glb", lambda *a: g)
            t = {"cast": [{"model": 1, "start": "left", "end": "left"}, {"model": 2, "start": "right", "end": "right", "action": "wave"}], "speaker": 0, "text": "Chào bạn", "scenery": True, "tall": True}
            for _ in range(2): assert c.post(u + "/take", json=t, headers=H).status_code == 200; assert not done()["error"], cast.state
            got = c.get(u + "/cast").json(); assert len(got["takes"]) == 1 and got["takes"][0]["take"]["text"] == "Chào bạn" and said[-1] == {"id": "MINE", "pitch": 1.1}
            assert c.get(f"{u}/take/{got['takes'][0]['at']}").headers["content-type"] == "video/mp4"
            a = json.loads(job.read_text()); assert a["width"] == 540 and len(a["actors"]) == 2 and a["props"] and not db.one("SELECT 1 FROM videos")
            assert c.post(u + "/take", json={**t, "cast": [{"model": 3}]}, headers=H).status_code == 400
        finally:
            main.web.dependency_overrides.clear()
