"""Unity: the command, one start for many shots, caching, background for text scenes, and falling back when it fails."""
import json
import sys
import time

import pytest

from app import config, db, media, tools, unity

FAKE = '''#!%s
import json, sys, pathlib
from PIL import Image
a = sys.argv
home = pathlib.Path(__file__).parent
runs = home / "runs"; n = len(runs.read_text()) if runs.exists() else 0; runs.write_text("x" * (n + 1))
assert "-batchmode" in a and "-nographics" not in a and a[a.index("-executeMethod") + 1] == "YouToolRender.Run"
root = pathlib.Path(a[a.index("-projectPath") + 1])
assert (root / "Assets/Editor/YouToolRender.cs").exists() and json.loads((root / "Packages/manifest.json").read_text())
if (home / "fail").exists():
    pathlib.Path(a[a.index("-logFile") + 1]).write_text((home / "fail").read_text()); sys.exit(1)
if n == 0: sys.exit(10)
for c in json.load(open(a[a.index("-ytspec") + 1]))["clips"]:
    d = pathlib.Path(c["folder"]); d.mkdir(parents=True)
    im = Image.new("RGB", (c["width"], c["height"]), (200, 30, 30) if c["kind"] == "shot" else (30, 30, 200))
    for i in range(c["frames"]): im.save(d / ("f_%%04d.jpg" %% (i + 1)))
'''


@pytest.fixture
def fake(world, tmp_path, monkeypatch):
    home = tmp_path / "6000.6.9f1"
    home.mkdir()
    (home / "Unity").write_text(FAKE % sys.executable)
    (home / "Unity").chmod(0o755)
    monkeypatch.setenv("YOUTOOL_UNITY", str(home / "Unity"))
    monkeypatch.setattr(media, "FPS", 4)
    unity.last.update(error="", at=0.0)
    yield home
    unity.last.update(error="", at=0.0)


def scene(kind, **k):
    return {"narration": "a", "visual": kind, "heading": "Chữ", "points": [], "stat": "", "bars": [], "objects": [], "video_prompt": "", **k}


CUBE = [{"shape": "cube", "color": "red", "x": 0, "y": 0, "z": 1, "size": 1, "motion": "spin"}]


def test_one_start_for_a_whole_video_then_cache(fake):
    size, pal = (64, 36), media.PALETTES[0]
    sc = {"scenes": [scene("title"), scene("blender", objects=CUBE), scene("blender", objects=[{**CUBE[0], "color": "blue"}])]}
    assert unity.version(unity.find()) == "6000.6.9f1" and media.unity_prepare(sc, size, pal)
    assert (fake / "runs").read_text() == "xx"  # lần đầu đổi hệ màu nên chạy lại đúng một lần
    shot, back = media.unity_cached(sc["scenes"][1], size, pal), media.unity_cached(sc["scenes"][0], size, pal)
    assert shot and back and shot != back and not list((db.DATA / "clips").glob("unity-*[0-9a-f]/"))
    assert media.unity_prepare(sc, size, pal) and (fake / "runs").read_text() == "xx"


def test_scene_uses_shot_and_background(fake, tmp_path):
    size, pal = (128, 72), media.PALETTES[0]
    a, b = scene("blender", objects=CUBE), scene("stat", stat="7")
    assert media.unity_prepare({"scenes": [a, b]}, size, pal)
    aud = tmp_path / "a.wav"
    media.ff("-f", "lavfi", "-i", "sine=d=0.6", aud)
    for i, (s, want) in enumerate(((a, 0), (b, 2))):
        seg = tmp_path / f"s{i}.mkv"
        media.render_scene(s, aud, [], size, "vi", pal, seg, True)
        media.ff("-i", seg, "-frames:v", 1, tmp_path / f"{i}.png")
        px = media.Image.open(tmp_path / f"{i}.png").convert("RGB").getpixel((2, 2))
        assert max(range(3), key=lambda c: px[c]) == want
    assert (tmp_path / "s0.clip").read_text() and not (tmp_path / "s1.clip").read_text()  # ảnh bìa không lấy nền trơn


def test_failure_is_explained_and_not_retried_at_once(fake):
    (fake / "fail").write_text("x\nNo valid Unity Editor license found. Please activate your license.\n")
    sc, arg = {"scenes": [scene("title")]}, ((64, 36), media.PALETTES[0])
    assert not media.unity_prepare(sc, *arg) and "giấy phép" in unity.last["error"]
    assert "giấy phép" in db.one("SELECT text FROM events ORDER BY id DESC LIMIT 1")["text"]
    assert not media.unity_prepare(sc, *arg) and (fake / "runs").read_text() == "x"
    (fake / "fail").unlink()
    tools.try_unity()  # nút Dựng thử luôn thử lại thật
    for _ in range(100):
        if not tools.state["tool"]:
            break
        time.sleep(.2)
    assert "Unity dựng được" in tools.state["unity"] and not tools.state["error"] and (db.DATA / "unity/test.mp4").exists()


def test_choice(fake, monkeypatch):
    from app import engine
    assert unity.chosen() and engine.max_3d() == 8
    config.put("engine_3d", config.validate("engine_3d", "blender"))
    assert not unity.chosen() and engine.max_3d() == 3 and unity.stage()  # nhân vật diễn vẫn quay được
    with pytest.raises(ValueError):
        config.validate("engine_3d", "maya")
    config.put("engine_3d", "auto")
    monkeypatch.setenv("YOUTOOL_UNITY", "/khong/co")
    assert not unity.chosen()


def test_new_project_is_marked(fake):
    exe = unity.find()
    root = unity._project(exe)
    assert unity.version(exe) in (root / "ProjectSettings/ProjectVersion.txt").read_text()  # thiếu thì Unity tải thêm hàng chục gói


def test_a_missing_licence_is_waited_for(fake, monkeypatch):
    """No licence is not the video's fault: the job waits and comes back, and waiting never uses up its tries."""
    from app import activity, engine
    (fake / "fail").write_text("No valid Unity Editor license found"); runs = lambda: len((fake / "runs").read_text())
    vid = db.insert("videos", title="Phim", angle="", format="short", status="scripted", script="{}", publish_at=time.time())
    monkeypatch.setitem(engine.JOBS, "render", lambda v: unity.render([{"folder": str(fake / "c"), "frames": 1}])); db.enqueue("render", vid)
    job = lambda: db.one("SELECT * FROM jobs WHERE kind='render' AND ref=?", vid)
    for i in range(6):
        db.run("UPDATE jobs SET run_at=0"); engine.execute(engine.claim(True))
        assert job()["status"] == "queued" and job()["attempts"] == 0 and 0 < job()["run_at"] - time.time() <= 606
    n = runs(); unity.last["at"] -= unity.BLOCKED + 1; db.run("UPDATE jobs SET run_at=0"); engine.execute(engine.claim(True)); assert runs() == n + 1  # đủ 10 phút mới mở Unity lại
    assert "Unity Hub" in activity.public()["projects"][0]["you"][0]["text"] and db.one("SELECT status FROM videos WHERE id=?", vid)["status"] == "scripted"
    (fake / "fail").write_text("YOUTOOL FAIL hỏng"); unity.last.update(error="", at=0.0); db.run("UPDATE jobs SET run_at=0"); engine.execute(engine.claim(True)); assert job()["attempts"] == 1  # lỗi thật thì có tính
    db.run("UPDATE jobs SET run_at=0"); engine.execute(engine.claim(True)); assert job()["attempts"] == 1 and job()["run_at"] > time.time() + 1700
    n = runs(); engine.rush_video(vid); engine.execute(engine.claim(True)); assert runs() == n + 1  # làm ngay thì thử thật


def test_finished_shots_survive_a_failure(fake, monkeypatch):
    from PIL import Image
    from pathlib import Path
    specs = [media.unity_spec("backdrop", (64, 64), media.PALETTES[0], n) for n in (1, 2)]
    def half(clips, *_):
        d = Path(clips[0]["folder"]); d.mkdir(parents=True)
        for i in range(clips[0]["frames"]): Image.new("RGB", (64, 64)).save(d / f"f_{i + 1:04d}.jpg")
        e = unity.UnityError("Unity chưa có giấy phép. x"); e.wait = 605; raise e
    monkeypatch.setattr(unity, "render", half)
    with pytest.raises(unity.UnityError): media.unity_clips(specs)
    assert [media._cache("unity", s).exists() for s in specs] == [True, False]
    monkeypatch.setattr(unity, "chosen", lambda: "x"); monkeypatch.setattr(media, "unity_clips", lambda s: half([{"folder": str(fake / "z"), "frames": 0}]))
    with pytest.raises(media.RenderError) as e: media.unity_prepare({"scenes": [{"visual": "act"}]}, (64, 64), media.PALETTES[0], {0: {}})
    assert e.value.wait == 605


def test_a_slow_start_is_tried_again_at_once(fake, monkeypatch):
    (fake / "fail").write_text('[Package Manager] Could not connect to IPC stream "Upm-1" after 30.5 seconds.')
    clip = {"folder": str(fake / "c"), "frames": 2, "width": 8, "height": 8, "kind": "shot"}
    (fake / "runs").write_text("x")
    monkeypatch.setattr(unity.time, "sleep", lambda s: (fake / "fail").unlink(missing_ok=True))
    unity.render([clip]); assert (fake / "runs").read_text() == "xxx" and not unity.last["error"]
    (fake / "fail").write_text("Could not connect to IPC stream"); monkeypatch.setattr(unity.time, "sleep", lambda s: None)
    with pytest.raises(unity.UnityError, match="máy đang bận") as e: unity.render([clip])
    assert 0 < e.value.wait <= 605
