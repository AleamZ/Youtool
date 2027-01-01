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
    assert not unity.chosen() and engine.max_3d() == 3
    with pytest.raises(ValueError):
        config.validate("engine_3d", "maya")
    config.put("engine_3d", "auto")
    monkeypatch.setenv("YOUTOOL_UNITY", "/khong/co")
    assert not unity.chosen()


def test_new_project_is_marked(fake):
    exe = unity.find()
    root = unity._project(exe)
    assert unity.version(exe) in (root / "ProjectSettings/ProjectVersion.txt").read_text()  # thiếu thì Unity tải thêm hàng chục gói
