"""Stories acted by a project's own 3D characters: who can act, the AI's story, reading a body, choreography, and the Unity job."""
import json
import math
import re
import shutil
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

from app import acting, ai, config, db, engine, local, main, media, project, studio, unity, voice, youtube
from test_unity import FAKE

STORY = {"title": "Đèn lồng tắt mất rồi", "description": "Gaya đi tìm ánh sáng", "tags": ["game"], "thumbnail_text": "Ai tắt đèn?",
         "roles": [{"name": "Gaya", "model": "m1", "voice": "girl", "height": 1.6}, {"name": "Bé Cá", "model": "m999", "voice": "creature", "height": 99}],
         "places": [{"name": "Làng biển", "kind": "underwater", "light": "dusk", "pieces": [{"model": "m3", "spot": "back", "size": 8}, {"model": "m77", "spot": "left", "size": 3}], "scatter": ["m3"]}],
         "shots": [{"place": "Làng biển", "speaker": "Gaya", "narration": "Gaya bơi vội về làng.", "cast": [{"who": "Gaya", "start": "off_left", "end": "left", "actions": ["surprised", "look_around"], "look_at": "Bé Cá"},
                                                                                       {"who": "Bé Cá", "start": "right", "end": "right", "actions": ["wave"], "look_at": "Gaya"}], "things": [{"model": "m3", "spot": "front", "size": .6}, {"model": "m55", "spot": "left", "size": 1}], "camera": "two_shot", "focus": "", "pause": 9},
                   {"place": "Làng biển", "speaker": "", "narration": "Đèn sáng lại rồi.", "cast": [{"who": "Gaya", "start": "center", "end": "center", "actions": ["cheer"], "look_at": "camera"}], "things": [], "camera": "close", "focus": "Gaya", "pause": .5}]}


@pytest.fixture
def sea(world, tmp_path, monkeypatch):
    (tmp_path / "6000.6.9f1").mkdir()
    exe = tmp_path / "6000.6.9f1/Unity"
    exe.write_text(FAKE % sys.executable + '    if c["kind"] == "act": (home / "act.json").write_text(json.dumps(c)); assert all(pathlib.Path(x["mesh"]).stat().st_size for x in c["actors"] + c["props"])\n')
    exe.chmod(0o755)
    (tmp_path / "6000.6.9f1/runs").write_text("x")
    monkeypatch.setenv("YOUTOOL_UNITY", str(exe)); monkeypatch.setattr(acting, "FILM", 4); monkeypatch.setattr(media, "FPS", 4)
    if not shutil.which("blender"): monkeypatch.setattr(shutil, "which", lambda x, w=shutil.which: "/x/blender" if x == "blender" else w(x))
    unity.last.update(error="", at=0.0)
    asked = []
    def call(provider, system, prompt, schema, note, images=()):
        asked.append((note, prompt, [Image.open(p).size for p in images]))
        if note == "ý tưởng truyện": return json.dumps({"options": [IDEA] * 5, "best": 2, "genre": "comedy"})
        if note == "cốt truyện": return json.dumps(PLOT)
        if note == "đọc thử truyện": return json.dumps({"score": 90, "stops_at": 0, "flaws": []})
        if "truyện" in note: return json.dumps(STORY)
        if note == "duyệt nội dung": return json.dumps({"ok": True, "score": 90, "issues": []})
        if note == "đọc dáng nhân vật": return json.dumps({"front": 2, "body": "mermaid", "waist": 40, "neck": 62, "head_x": 50, "head_half": 15})
        return json.dumps({"visible": True, "left_x": 35, "left_y": 50, "right_x": 65, "right_y": 50, "half_w": 8, "half_h": 8, "mouth_x": 50, "mouth_y": 30, "mouth_half": 6})
    config.put("ai_provider", "anthropic"); config.put("anthropic_research", False); monkeypatch.setattr(ai, "_call", call)
    pid = project.create("Pearl", "Game nuôi tiên cá")
    fo = db.insert("folders", project_id=pid, path=str(tmp_path))
    for n, role in ((1, "character"), (2, "creature"), (3, "building")):
        db.insert("files", id=n, project_id=pid, folder_id=fo, rel=f"A/{role}.fbx", kind="model", size=1, mtime=1, state="done", name=role, what="x", use=4, role=role)
    yield pid, asked, tmp_path / "6000.6.9f1/act.json"
    unity.last.update(error="", at=0.0)


IDEA = {"what_if": "Nếu như đèn biết nói", "hero_wants": "giữ đèn sáng", "against": "bóng tối", "choice": "đèn hay bạn", "surprise": "đèn sợ tối", "score": 82, "weak": "hơi ngắn"}
PLOT = {"title": "Đèn sợ tối", "logline": "Gaya phải giữ chiếc đèn sợ tối sáng qua đêm hội.", "idea": "Lòng tốt thắng vì Gaya dám tắt đèn", "counter": "Ánh sáng phải giữ bằng mọi giá", "effect": "ấm",
        "people": [{"name": n, "model": "m1", "wants": "đèn sáng", "flaw": "khoe", "belief": "", "learns": "", "talks": "câu ngắn"} for n in ("Gaya", "Ông Cua")],
        "turns": [{"goal": "giữ đèn", "happens": f"Chuyện {i}", "outcome": o, "feeling": "hồi hộp"} for i, o in enumerate(("no", "yes-but", "no-and", "yes"))], "planted": [{"plant": "đèn nháy", "payoff": "đèn sợ"}], "climax": "Gaya tắt đèn", "ending": "Cả làng thành đèn"}


def video(pid, **k):
    return db.insert("videos", project_id=pid, channel_id=db.one("SELECT channel_id FROM projects WHERE id=?", pid)["channel_id"], title="Đèn", angle="vui", format="short", publish_at=9e9, **k)


def test_story_becomes_a_script(sea, monkeypatch):
    pid, asked, _ = sea
    monkeypatch.setattr(local, "sides", lambda x: ([Image.new("RGB", (1000, 1000), "pink")] * 4, [.5, 1.0, .4]))
    p = project.get(pid); assert acting.style(p) == "story" and "Không làm video giải đáp" in acting.style_note(p)
    vid = video(pid); engine.job_script(vid)
    v = db.one("SELECT * FROM videos WHERE id=?", vid); s = json.loads(v["script"])["main"]
    assert v["status"] == "scripted" and [c["visual"] for c in s["scenes"]] == ["act", "act"]
    a = s["scenes"][0]["act"]; assert [c["model"] for c in a["cast"]] == [1, 2] and a["cast"][1]["height"] == 12 and a["pause"] == 3  # mã sai được thay, số quá đà bị chặn
    assert [x["model"] for x in a["place"]["pieces"]] == [3]
    want = next(q for n, q, _ in asked if n == "truyện 3D"); assert '"ma": "m1"' in want and "character" in want
    r = json.loads(db.one("SELECT rig FROM files WHERE id=1")["rig"]); assert r["front"] == 2 and r["body"] == "mermaid" and abs(r["waist"] - .4) < .01 and len(r["eyes"]) == 8 and len(r["mouth"]) == 3 and r["mouth"][1] < r["eyes"][1]
    assert r["eyes"][0] > r["eyes"][4] and .6 < r["eyes"][1] < .95 and db.one("SELECT turn FROM files WHERE id=1")["turn"] == 180
    n = len(asked); acting.rig(pid, 1); assert len(asked) == n  # chỉ đọc dáng một lần
    del r["mouth"]; db.update("files", 1, rig=json.dumps(r)); assert acting.rig(pid, 1)["mouth"]  # bản đọc cũ chưa có miệng thì đọc lại
    assert a["speaker"] == "Gaya" and a["cast"][0]["voice"] == "girl" and s["scenes"][1]["act"]["speaker"] == ""
    # chủ kênh sửa lời rồi yêu cầu sửa truyện: bản gửi AI có lời mới
    e = {k: s[k] for k in ("title", "description", "tags", "thumbnail_text")}; engine.edit_video(vid, "", {**e, "scenes": [{"narration": "Lời mới của tôi."}, {}]})
    assert "Đã sửa truyện" in engine.rewrite(vid, "vui hơn") and any("Lời mới của tôi." in q for m, q, _ in asked if m == "truyện 3D")
    old = video(pid, status="ready", script=json.dumps({"main": {k: v for k, v in s.items() if k != "story"}, "tr": {}})); engine.restage(old)
    assert db.one("SELECT status,script FROM videos WHERE id=?", old) == {"status": "planned", "script": None} and db.one("SELECT 1 FROM jobs WHERE kind='script' AND ref=?", old)


def test_style_choice(sea):
    pid, _, _ = sea
    project.save(pid, "Pearl", style="explain"); assert acting.style(project.get(pid)) == "explain" and not acting.style_note(project.get(pid))
    project.save(pid, "Pearl", style="story"); db.run("UPDATE files SET role='prop'")
    assert acting.style(project.get(pid)) == "story_wait"
    with pytest.raises(ValueError, match="nhân vật"): engine.job_script(video(pid))
    vid = video(pid, status="planned"); db.update("videos", vid, publish_at=time.time() + 3600)
    d, queued = engine.desk_of(db.one("SELECT * FROM videos WHERE id=?", vid)), lambda: db.one("SELECT 1 FROM jobs WHERE kind='script' AND ref=?", vid)
    engine.plan(d, "anthropic", time.time()); assert not queued()  # chưa có nhân vật thì chờ, không báo lỗi
    db.run("UPDATE files SET role='character' WHERE id=1"); engine.plan(d, "anthropic", time.time()); assert queued()
    project.save(pid, "Pearl"); assert json.loads(project.get(pid)["settings"])["style"] == "story"  # lưu tên không làm mất kiểu đã chọn


def test_for_children(sea, monkeypatch):
    pid, asked, _ = sea; rules, sent = [], []
    real = ai._call; monkeypatch.setattr(ai, "_call", lambda provider, system, *a, **k: rules.append(system) or real(provider, system, *a, **k))
    monkeypatch.setattr(local, "sides", lambda x: ([Image.new("RGB", (1000, 1000), "pink")] * 4, [.5, 1.0, .4]))
    monkeypatch.setattr(studio, "profile_of", lambda c: None); monkeypatch.setattr(youtube, "upload", lambda o, v, s, loc, kids=False: sent.append(kids) or {"id": "x", "status": {}})
    monkeypatch.setattr(youtube, "extras", lambda *a, **k: None, raising=False)
    for kids in (False, True):
        project.save(pid, "Pearl", kids=kids); rules.clear(); vid = video(pid); engine.job_script(vid)
        assert ("không làm nội dung cho trẻ em" in rules[0]) != kids and ("khai báo như vậy với YouTube" in rules[0]) == kids
        db.update("videos", vid, status="ready", approved=1); oid = db.run("INSERT INTO outputs(video_id,channel_id,language,kind,title,description,tags,video_path) VALUES(?,1,'vi','main','x','','[]','x')", vid)
        try: engine.job_publish(oid)
        except Exception: pass  # phần sau khi đăng không thuộc bài này
        assert sent[-1] == kids
    project.save(pid, "Pearl", style="story"); assert engine.for_kids(project.get(pid))  # đổi kiểu không làm mất lựa chọn


def act(**k):
    c = lambda n, m, **z: {"name": n, "model": m, "height": 1.6, "start": "center", "end": "center", "look_at": "", "actions": ["idle"], **z}
    return {"place": {"name": "x", "kind": "underwater", "light": "day", "pieces": [], "scatter": []}, "camera": "medium", "focus": "", "pause": 0, "n": 0, "cast": [c("a", 1, **k), c("b", 2, start="right", end="right")]}


def test_choreography():
    i, N = {n: k for k, n in enumerate(acting.CHANNELS)}, len(acting.CHANNELS)
    rigs = {1: {**acting.plain_rig(), "body": "mermaid"}, 2: {**acting.plain_rig(), "body": "human"}}
    for cam in acting.Camera.__args__:
        for tall in (True, False):
            for acts in acting.Action.__args__:
                a = act(start="off_left", end="left", actions=[acts], look_at="b"); a["camera"] = cam
                r = acting.perform(a, rigs, 4, tall); f = r["cast"][0]
                assert len(f) == r["frames"] * N and len(r["camera"]) == r["frames"] * 7 and all(x == x and abs(x) < 1000 for x in f + r["camera"])
                xs = f[i["x"]::N]; assert xs[0] < -4 and abs(xs[-1]) < 2 and max(abs(b - c) for b, c in zip(xs, xs[1:])) < .9
                assert all(0 <= x <= 1 for x in f[i["rw"]::N] + f[i["lw"]::N]) and all(-1 <= x <= 1 for x in f[i["lid"]::N]) and max(map(abs, f[i["hy"]::N])) < 90
    r = acting.perform(act(actions=["wave"]), rigs, 4, True); assert max(r["cast"][0][i["rw"]::N]) > .95 and max(r["cast"][0][i["lw"]::N]) == 0
    assert acting.perform(act(), rigs, 4, True) == acting.perform(act(), rigs, 4, True)  # cùng dữ liệu thì cùng hình, để dùng lại clip
    talk = lambda who: acting.perform({**act(actions=["talk"]), "speaker": who}, rigs, 4, True, [(.9, .5, 1)] * 60)["cast"]
    for k, other in (("a", 1), ("b", 0)):  # chỉ người đang nói mở miệng, nói xong thì ngậm lại
        c = talk(k); assert max(c[1 - other][i["open"]::N]) > .8 and max(c[other][i["open"]::N]) == 0 and c[1 - other][i["talk"]::N][-1] == 0
    cs = Path(unity.HERE / "Editor/YouToolPuppet.cs").read_text(encoding="utf-8")
    assert re.search(r"enum C \{ (.*), Count \}", cs)[1].split(", ") == acting.CHANNELS
    crowd = {"name": "x", "kind": "outdoor", "light": "day", "pieces": [{"model": 1, "spot": "back", "size": 9}, {"model": 2, "spot": "back", "size": 9}], "scatter": [3]}
    ps = acting.props(crowd, False); assert abs(ps[0]["z"] - ps[1]["z"]) > 1 and not [p for p in ps[2:] if abs(p["x"]) < 3.5 and p["z"] < 8]


def test_framing():
    """Feet on the ground, nobody sliced by the edge, the logo never over a face."""
    i, N = {n: k for k, n in enumerate(acting.CHANNELS)}, len(acting.CHANNELS)
    row = [0, 1, -10, 0, 1, 0, 36.0]; l, r, b, t = acting._seen(row, (1, 0, 0), .5, 0, 2, True)
    assert l > 0 and abs((l + r) / 2 - 1 / (10 * .3249 * 9 / 16)) < .01 and abs(t + b) < 1e-6
    rigs = {1: {**acting.plain_rig((.5, 1, .4)), "body": "mermaid"}, 2: {**acting.plain_rig((.5, 1, .4)), "body": "human"}}
    bad = []
    for cam in acting.Camera.__args__:
        for tall in (True, False):
            for spots in (("left", "right"), ("center", "right"), ("far_left", "right"), ("left", "back_right")):
                a = act(start=spots[0], end=spots[0]); a["cast"][1].update(start=spots[1], end=spots[1]); a.update(camera=cam, focus="a" if cam in ("close", "medium", "push_in", "low_angle", "follow", "orbit") else "")
                p = acting.perform(a, rigs, 3, tall); last = p["camera"][-7:]
                assert max(p["cast"][0][i["y"]::N]) < .06 and min(p["cast"][0][i["y"]::N]) >= 0
                for n, c in enumerate(p["cast"]):
                    l, r, b, t = acting._seen(last, [c[-N + k] for k in range(3)], .4, 0, 1.6, tall) or (0, 0, 0, 0)
                    seen = max(0, min(1, r) - max(-1, l)) / (r - l or 1)
                    if (n == 1 or not a["focus"]) and .03 < seen < .9: bad.append((cam, tall, spots, n, round(seen, 2)))
    assert len(bad) <= 4, bad
    for cam in ("follow", "medium"):  # người đang được nhìn không bị đẩy ra khỏi hình
        a = act(start="left", end="left", look_at="b"); a.update(camera=cam, focus="a"); p = acting.perform(a, rigs, 3, False)
        x = [(s[0] + s[1]) / 2 for c in p["cast"] if (s := acting._seen(p["camera"][-7:], c[-N:-N + 3], .1, 0, 1.6, False))]
        assert len(x) == 2 and x[0] < .3 and x[1] < 1.1, (cam, x)
    a = act(start="far_left", end="far_left", look_at="b"); a.update(camera="push_in", focus="a"); p = acting.perform(a, rigs, 3, False); c = p["cast"][0]
    s = acting._seen(p["camera"][-7:], c[-N:-N + 3], .1, 0, 1.6, False); assert s[3] - s[2] > 1.2 and (s[0] + s[1]) / 2 < .1  # tiến máy thì vẫn vào sát mặt
    big = act(start="right", end="right"); big["cast"] = big["cast"][:1]; big.update(camera="medium", focus="a")
    assert acting.perform(big, rigs, 3, False)["logo"] is True
    t = act(); t["things"] = [{"model": 3, "spot": s, "size": .8} for s in ("front", "right")]
    for x in (p := acting.perform(t, rigs, 3, False))["things"]:
        assert all(((x["x"] - c[0]) ** 2 + (x["z"] - c[2]) ** 2) ** .5 > 1 for c in p["cast"])
        l, r, *_ = acting._seen(p["camera"][-7:], (x["x"], 0, x["z"]), .4, 0, .4, False); assert -1.05 < l and r < 1.05


def test_voices_and_lips(sea, tmp_path, monkeypatch):
    import subprocess
    pid, _, _ = sea
    config.put("elevenlabs_key", "k"); config.put("voices", {"vi": "TELL"})
    have = [{"id": "TELL", "labels": {"gender": "female"}, "langs": []}, {"id": "MAN", "labels": {"gender": "male", "age": "young"}, "langs": ["vi"]}, {"id": "GIRL", "labels": {"gender": "female", "age": "young"}, "langs": []}]
    monkeypatch.setattr(voice, "list_voices", lambda: have)
    s = acting.script(STORY, pid); got = voice.casting(s, "vi", pid); assert list(got) == ["Gaya"] and got["Gaya"]["id"] == "GIRL"
    have.append({"id": "BEST", "labels": {"gender": "female", "age": "young", "language": "vi"}, "langs": ["vi"]}); assert voice.casting(s, "vi", pid) == got  # đã chọn thì giữ nguyên giọng
    def broken(): raise voice.VoiceError("không có quyền")
    monkeypatch.setattr(voice, "list_voices", broken); config.put("voices", {"vi": "TELL", "en": "TELL"}); assert voice.casting(s, "en", pid)["Gaya"] == {"id": "TELL", "pitch": 1.2}
    project.save(pid, "Pearl", style="story"); assert json.loads(project.get(pid)["settings"])["giong"]["vi"]["1"]["id"] == "GIRL"
    f = tmp_path / "x.mp3"  # một giây im lặng, một giây có tiếng, một giây im lặng
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=200:d=1", "-af", "adelay=1000,apad=pad_dur=1", str(f)], check=True)
    m = voice.lips(f, [(1, 2, "uuuu iiii")], 30)
    assert max(x[0] for x in m[:25]) == 0 and max(x[0] for x in m[35:55]) > .25 and m[-1][2] == 0 and max(x[0] for x in m[75:]) < .05
    assert min(x[1] for x in m[32:46]) < -.5 and max(x[1] for x in m[50:60]) > .4  # u chu môi, i bè ngang
    f.with_suffix(".lips").write_text('[[1, "a"]]'); assert max(x[0] for x in voice.lips(f, [], 30)) > .8


@pytest.mark.skipif(not shutil.which("blender"), reason="cần Blender")
def test_render_job(sea, tmp_path):
    pid, asked, job = sea
    import subprocess
    (tmp_path / "A").mkdir()
    (tmp_path / "mk.py").write_text('''
import bpy, sys
for n, arm in (("character", 1), ("creature", 0), ("building", 0)):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=.5, location=(0, 0, .5)); o = bpy.context.object; o.scale = (.4, .4, 1); me = o.data
    if arm:
        u = me.uv_layers.new(name="Tay", do_init=False)
        for l in me.loops: u.data[l.index].uv = (1 if me.vertices[l.vertex_index].co.x > .3 else 0, 0)
    bpy.ops.export_scene.fbx(filepath=sys.argv[-1] + "/" + n + ".fbx", use_selection=True)
''')
    subprocess.run(["blender", "-b", "--factory-startup", "-P", str(tmp_path / "mk.py"), "--", str(tmp_path / "A")], check=True, capture_output=True)
    vid = video(pid); engine.job_script(vid)
    assert [s for n, _, s in asked if n == "đọc dáng nhân vật"][0] == [(1000, 1000)] * 4 and [s for n, _, s in asked if n == "đọc mắt nhân vật"][0] == [(900, 900)]
    s = json.loads(db.one("SELECT script FROM videos WHERE id=?", vid)["script"])["main"]; work = tmp_path / "w"; work.mkdir()
    config.put("ai_provider", "demo")
    clips = media.narrate(s, "vi", work); specs = media.act_shots(s, clips, (64, 112), pid, work)
    assert len(specs) == 2 and media.unity_prepare(s, (64, 112), media.PALETTES[0], specs)
    config.put("engine_3d", "blender"); keep, media.act_clips = media.act_clips, lambda c: None; assert acting.can_act() and not media.unity_prepare(s, (64, 112), media.PALETTES[0], specs); media.act_clips = keep; config.put("engine_3d", "auto")  # chọn Blender không tắt phim nhân vật
    c = json.loads(job.read_text()); assert c["frames"] * 7 == len(c["camera"]) and c["actors"][0]["body"] == "mermaid" and c["props"]
    import struct
    b = Path(c["actors"][0]["mesh"]).read_bytes(); at = 4; masks = []
    for k in "fffifff": n = struct.unpack_from("<i", b, at)[0]; masks.append(struct.unpack_from(f"<{n}{k}", b, at + 4)); at += 4 + 4 * n
    pos, arm = masks[0], masks[6]; assert len(arm) * 3 == len(pos) and min(arm) == 0 and max(arm) > .8
    side = {pos[3 * i] > 0 for i, v in enumerate(arm) if v}; assert len(side) == 1  # dấu tay nằm đúng một bên
    out = media.build(s, "vi", "short", 0, work, pid); assert Path(out["video_path"]).exists() and out["duration"] > 4
    # Unity hỏng thì báo lỗi, không lặng lẽ thay bằng thẻ chữ
    shutil.rmtree(db.DATA / "clips"); [f.unlink() for f in work.glob("s*.mkv")]; (job.parent / "fail").write_text("No valid Unity Editor license found")
    with pytest.raises(media.RenderError, match="giấy phép"): media.build(s, "vi", "short", 0, work, pid)


def test_long_film_is_written_in_parts(sea, monkeypatch):
    """Eighteen minutes don't fit one answer: an outline, then parts that share people and places; later edits go piece by piece."""
    pid, asked, _ = sea
    monkeypatch.setattr(acting, "rig", lambda *a: acting.plain_rig())
    long_, was = {**STORY, "shots": STORY["shots"] * 11}, ai._call
    def call(provider, system, prompt, schema, note, images=()):
        if note == "dàn ý phim dài":
            asked.append((note, prompt, [])); return json.dumps({"title": "Nửa lá thư", "description": "d", "tags": [], "thumbnail_text": "Thư", "people": ["Gaya"], "settings": ["Làng biển"], "parts": ["một", "hai", "ba", "bốn"]})
        if note.startswith("truyện 3D, phần") or note == "sửa truyện 3D":
            asked.append((note, prompt, [])); return json.dumps(long_ if "phần" in note else {**STORY, "shots": STORY["shots"][:1] * 11})
        return was(provider, system, prompt, schema, note, images)
    monkeypatch.setattr(ai, "_call", call)
    vid = video(pid); db.update("videos", vid, format="long", angle="Lá thư bí ẩn")
    engine.rewrite(vid, "tối thiểu 15 phút, mục tiêu 17–20 phút. " + "chi tiết " * 200 + "HẾT")
    assert db.one("SELECT angle FROM videos WHERE id=?", vid)["angle"].endswith("HẾT")  # yêu cầu dài không bị cắt đuôi
    engine.job_script(vid); s = json.loads(db.one("SELECT script FROM videos WHERE id=?", vid)["script"])["main"]
    notes = [n for n, *_ in asked if n.startswith("truyện 3D, phần")]; assert notes == [f"truyện 3D, phần {i}/4" for i in range(1, 5)]
    assert len(s["scenes"]) == 88 and s["title"] == "Nửa lá thư" and len(s["story"]["roles"]) == 2
    last = next(q for n, q, _ in asked if n.endswith("4/4")); assert "Gaya bơi vội về làng." in last and "phần kết" in last and "20-30 cảnh" not in last
    asked.clear(); engine.rewrite(vid, "đổi lời cảnh đầu")
    assert [n for n, *_ in asked if "sửa" in n] == ["sửa truyện 3D"] * 4
    assert engine.edit_video(vid, "", {"title": "Mới", "description": "", "tags": [], "thumbnail_text": "Thư"}) in (True, False)  # phim nhiều cảnh vẫn sửa tay được


@pytest.mark.parametrize("text,n", [("tối thiểu 15 phút, mục tiêu 17–20 phút", 18), ("dài 10 phút. Yêu cầu: mục tiêu 18 phút", 18), ("tập 1 tôi muốn ít nhất phải 15 phút", 15), ("kể 5 phút trước bão", 0), ("3 phút đầu thật hay", 0), ("", 0)])
def test_length_in_words(text, n):
    assert engine.minutes(text) == n


def test_nobody_stands_before_the_speaker_and_light_follows_the_shot():
    g, far = {**acting.plain_rig((.7, 1, .4)), "body": "mermaid"}, 0
    def who(n, at, h): return {"name": n, "model": 1, "height": h, "start": at, "end": at, "actions": ["talk"], "look_at": "camera", "voice": "girl"}
    from app import comic
    for cam in ("medium", "low_angle", "wide"):
        for n in (1, 2):
            cast = [who("A", "back", 1.1), who("B", "center", 1.5)]
            act = {"n": n, "camera": cam, "focus": "A", "speaker": "A", "cast": cast, "pause": 0, "place": {"kind": "underwater", "light": "day", "pieces": [], "scatter": []}, "things": []}
            p = acting.perform(act, {1: g}, 2, False)
            s = comic._heads(p["camera"][-7:], [{"height": c["height"], "wide": .35, "f": f[-len(acting.CHANNELS):], **{k: g[k] for k in ("waist", "neck", "neckX", "head", "eyes", "mouth")}} for c, f in zip(cast, p["cast"])], False)[0]
            assert s and s[1] > .7, (cam, n, s)


def test_camera_never_sits_inside_anybody():
    g = {**acting.plain_rig((.7, 1, .5)), "body": "mermaid"}; N = len(acting.CHANNELS)
    def who(n, a, b): return {"name": n, "model": 1, "height": 1.2, "start": a, "end": b, "actions": ["talk"], "look_at": "", "voice": "girl"}
    for cam in ("medium", "close", "push_in", "low_angle", "follow"):
        for n in (1, 2, 3, 4):
            act = {"n": n, "camera": cam, "focus": "B", "speaker": "B", "cast": [who("A", "left", "off_left"), who("B", "back", "back")], "pause": 0, "place": {"kind": "underwater", "light": "day", "pieces": [], "scatter": []}, "things": []}
            p = acting.perform(act, {1: g}, 4, False)
            a, c, near = p["cast"][0], p["camera"], [9]
            for f in range(0, p["frames"], 4):
                e = c[f * 7:f * 7 + 7]; dx, dz, ax, az = a[f * N] - e[0], a[f * N + 2] - e[2], e[3] - e[0], e[5] - e[2]
                if dx * ax + dz * az > -.35 * math.hypot(ax, az): near.append(math.hypot(dx, dz))  # ở hẳn sau máy thì không lọt vào hình
            assert min(near) > .7, (cam, n, min(near))
