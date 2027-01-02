"""Character films made with Blender, from the same numbers Unity gets."""
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageStat

from app import acting, activity, config, gen, media, stage, unity

BALL = '''
import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_uv_sphere_add(radius=.5, segments=24, ring_count=16, location=(0, 0, .5)); o = bpy.context.object; o.scale = (.4, .4, 1)
m = bpy.data.materials.new("x"); m.use_nodes = True; o.data.materials.append(m)
next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = (.9, .05, .1, 1)
bpy.ops.export_scene.gltf(filepath=sys.argv[-1], export_format="GLB", use_selection=True)
'''


@pytest.mark.skipif(not shutil.which("blender"), reason="cần Blender")
def test_blender_films_an_acted_scene(world, tmp_path, monkeypatch):
    monkeypatch.setenv("YOUTOOL_BLENDER_ENGINE", "CYCLES"); monkeypatch.setattr(stage, "SAMPLES", 2); real = stage.render; monkeypatch.setattr(stage, "render", lambda c, each=None, samples=2: real(c, each, 2))
    (tmp_path / "b.py").write_text(BALL); subprocess.run(["blender", "-b", "--factory-startup", "-P", str(tmp_path / "b.py"), "--", str(tmp_path / "b.glb")], check=True, capture_output=True)
    gen.unpack(tmp_path / "b.glb", tmp_path / "b.bin", True); monkeypatch.setattr(media, "_bin", lambda n, rig=False: str(tmp_path / "b.bin"))
    g = {**acting.plain_rig((.4, 1, .4)), "body": "mermaid", "eyes": [-.06, .8, .03, .04, .06, .8, .03, .04], "mouth": [0, .7, .04]}
    cast = [{"name": "A", "model": 1, "height": 1.2, "start": "center", "end": "center", "actions": ["talk"], "look_at": "camera", "voice": "girl"}]
    act = {"n": 0, "camera": "medium", "focus": "A", "speaker": "A", "cast": cast, "pause": 0, "place": {"name": "x", "kind": "underwater", "light": "day", "pieces": [], "scatter": []}, "things": []}
    p = acting.perform(act, {1: g}, 1, False)
    spec = {"v": "x", "kind": "act", "width": 96, "height": 54, "fps": 30, "frames": 2, "seed": 1, "look": acting.look(act["place"], False), "props": [{"mesh": "b", "x": 3, "y": 0, "z": 4, "yaw": 20, "size": 1}], "camera": p["camera"][:14],
            "actors": [{"mesh": "b", "height": 1.2, "f": p["cast"][0], **{k: g[k] for k in ("body", "waist", "neck", "neckX", "head", "eyes", "mouth")}}]}
    config.put("engine_3d", "blender"); assert stage.films() and acting.can_act()
    out = media.act_cache(spec); work = out.with_suffix(""); work.mkdir(parents=True); Image.new("RGB", (96, 54), (1, 2, 3)).save(work / "f_0001.jpg"); kept = (work / "f_0001.jpg").read_bytes()
    seen = []; ff = media.ff; monkeypatch.setattr(media, "ff", lambda *a: (seen.append((work / "f_0001.jpg").read_bytes() == kept), shutil.copy(work / "f_0002.jpg", tmp_path / "two.jpg"), ff(*a)))
    media.act_clips([spec]); assert seen == [True] and out.exists() and not work.exists()  # khung đã quay trước khi bị ngắt được giữ lại
    im = Image.open(tmp_path / "two.jpg").convert("RGB"); r, gr, b = im.getpixel((48, 30)); assert r > 1.5 * gr and r > 1.5 * b, (r, gr, b)  # nhân vật đỏ ở giữa
    r, _, b = im.getpixel((6, 4)); assert b > r  # nước xanh ở nền
    media.act_clips([spec]); assert len(seen) == 1  # không quay lại cảnh đã có


def test_engine_choice_and_errors(world, monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda x: "/x/" + x); monkeypatch.setattr(unity, "find", lambda: "/x/Unity")
    config.put("engine_3d", "auto"); assert not stage.films(); a = media.act_cache({"kind": "act", "v": 1})
    config.put("engine_3d", "blender"); assert stage.films() and media.act_cache({"kind": "act", "v": 1}) != a and unity.stage()  # truyện tranh vẫn vẽ bằng Unity
    config.put("engine_3d", "auto"); monkeypatch.setattr(unity, "find", lambda: ""); assert stage.films()
    class P:
        code = 1
        def __init__(s, cmd, stdout, **k): stdout.write(b"Error: thu loi\n"); stdout.flush(); s.cmd = cmd
        def poll(s): return s.code
        def wait(s, t=0): pass
        def kill(s): s.killed = True; P.dead = True; s.code = 1
    monkeypatch.setattr(subprocess, "Popen", P); c = {"folder": str(tmp_path / "c"), "frames": 3}
    with pytest.raises(stage.StageError, match="thu loi"): stage.render([c])
    with pytest.raises(media.RenderError, match="Blender"): monkeypatch.setattr(media, "_unpacked", lambda s: s); media.unity_prepare({"scenes": [{"visual": "act"}]}, (64, 64), media.PALETTES[0], {0: {"kind": "act", "frames": 2}})
    P.code = None; monkeypatch.setattr(activity, "say", lambda s: (_ for _ in ()).throw(activity.Stopped()))
    with pytest.raises(activity.Stopped): stage.render([c])
    assert P.dead  # bấm dừng thì Blender tắt theo


@pytest.mark.skipif(not shutil.which("blender"), reason="cần Blender")
def test_raised_arm_stretches_the_sleeve(tmp_path):
    """The mark of an arm fades to nothing where its skin runs on into the body, and stays full further out."""
    src = (Path(gen.__file__).parent / "blender_models.py").read_text(encoding="utf-8").split("\nfor s in job[")[0]
    (tmp_path / "t.py").write_text(src + '''
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=60, y_subdivisions=60, size=1, rotation=(math.pi / 2, 0, 0)); o = bpy.context.object; bpy.context.view_layer.update()
x = [o.data.vertices[l.vertex_index].co.x for l in o.data.loops]; m = {o.name: [[], [], [1.0 if a > 0 else 0.0 for a in x]]}; ease([o], m); m = m[o.name][2]
assert all(w == 0 for a, w in zip(x, m) if a <= 0) and all(w > .99 for a, w in zip(x, m) if a > .08) and all(0 < w < .9 for a, w in zip(x, m) if 0 < a < .03)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_uv_sphere_add(radius=.5, segments=48, ring_count=48); o = bpy.context.object; o.scale = (2, .25, .3); bpy.context.view_layer.update()
co = [o.data.vertices[l.vertex_index].co for l in o.data.loops]; whole_ = [1.0 if c.x > .2 else -1.0 if c.x < -.2 else 0.0 for c in co]
m = {o.name: [[], [], list(whole_)]}; assert mend([o], m) == "" and m[o.name][2] == whole_
m = {o.name: [[], [], [0.0 if a < 0 and abs(c.y) < .25 and c.x > -.42 else a for a, c in zip(whole_, co)]]}; assert mend([o], m) == "mended"  # chỉ bàn tay và hai dải được đánh dấu
assert sum(a != b for a, b in zip(m[o.name][2], whole_)) < .03 * len(whole_)
print("TAY-XONG")
''', encoding="utf-8"); (tmp_path / "j.json").write_text("{}")
    r = subprocess.run(["blender", "-b", "--factory-startup", "-P", str(tmp_path / "t.py"), "--", str(tmp_path / "j.json")], capture_output=True, text=True); assert "TAY-XONG" in r.stdout, r.stdout[-800:] + r.stderr[-800:]


def test_chat_knows_what_films_and_what_draws(world, monkeypatch):
    from app import chat, engine
    monkeypatch.setattr(shutil, "which", lambda x: "/x/" + x); monkeypatch.setattr(unity, "find", lambda: "/x/Unity"); config.put("engine_3d", "blender")
    t = chat._context(engine.must_desk(0, 0), "đang vẽ bằng tool gì")["cong_cu_dung_hinh"]; assert t["phim_nhan_vat_3d"] == "Blender" and t["truyen_tranh_xem_truoc"] == "Unity"
    assert "engine_3d = " in t["ghi_chu"] and "engine_3d" in chat.SETTINGS and chat.perform({"do": "setting", "id": 0, "key": "engine_3d", "value": "unity"}, engine.must_desk(0, 0)) and not stage.films()
