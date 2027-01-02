"""Film versions of the game's characters: ordered once, paid only when asked, and swapped in without touching the game."""
import json
import shutil
import subprocess

import pytest

from app import acting, activity, cast, comic, config, db, engine, film, gen, local
from test_acting import sea, video  # noqa: F401

MAKE = '''
import bpy, sys
out = sys.argv[-1]
def ball(path, seg, film):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=.5, segments=seg, ring_count=seg, location=(0, 0, .5)); o = bpy.context.object; o.scale = (.4, .4, 1); me = o.data
    if not film:
        u = me.uv_layers.new(name="Tay", do_init=False)
        for l in me.loops: u.data[l.index].uv = (1 if me.vertices[l.vertex_index].co.x > .3 else 0, 0)
        return bpy.ops.export_scene.fbx(filepath=path, use_selection=True)
    o.scale = (2, 2, 5); m = bpy.data.materials.new("x"); m.use_nodes = True; me.materials.append(m); t = m.node_tree; b = next(n for n in t.nodes if n.type == "BSDF_PRINCIPLED")
    for name, size in (("Base Color", 64), ("Roughness", 32)):
        i = t.nodes.new("ShaderNodeTexImage"); i.image = bpy.data.images.new(name, size, size); i.image.generated_color = (.5, .4, .9, 1); i.image.pack(); t.links.new(i.outputs[0], b.inputs[name])
    i = t.nodes.new("ShaderNodeTexImage"); i.image = bpy.data.images.new("n", 32, 32); i.image.generated_color = (.5, .5, 1, 1); i.image.colorspace_settings.name = "Non-Color"; i.image.pack()
    n = t.nodes.new("ShaderNodeNormalMap"); t.links.new(i.outputs[0], n.inputs["Color"]); t.links.new(n.outputs[0], b.inputs["Normal"])
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True)
ball(out + "/A/character.fbx", 24, False); ball(out + "/film.glb", 48, True)
'''


@pytest.mark.skipif(not shutil.which("blender"), reason="cần Blender")
def test_film_version_replaces_the_game_model(sea, tmp_path, monkeypatch):
    pid, asked, _ = sea; (tmp_path / "A").mkdir(); (tmp_path / "mk.py").write_text(MAKE)
    subprocess.run(["blender", "-b", "--factory-startup", "-P", str(tmp_path / "mk.py"), "--", str(tmp_path)], check=True, capture_output=True)
    monkeypatch.setattr(gen, "_fetch", lambda url, out: shutil.copy(tmp_path / "film.glb", out))
    was = local._blender; monkeypatch.setattr(local, "_blender", lambda job, t: was({**job, "clean": False, "size": 200} if job.get("clean") else job, t))
    calls, states = [], ["IN_PROGRESS", "FAILED", "IN_PROGRESS", "SUCCEEDED"]
    def call(method, url, key, name, **kw):
        calls.append((method, url, kw)); return {"id": f"t{len(calls)}"} if method == "POST" else {"status": states.pop(0), "output": {"model_urls": {"glb": "x"}}, "task_error": {"message": "anh mo"}}
    monkeypatch.setattr(gen, "_call", call)
    row = lambda: db.one("SELECT * FROM files WHERE id=1")
    def go():
        db.run("UPDATE jobs SET run_at=0 WHERE kind='film_model' AND status='queued'"); j = engine.claim(False); assert j["kind"] == "film_model"; engine.execute(j); return db.one("SELECT * FROM jobs WHERE id=?", j["id"])
    acting.rig(pid, 1); game, old = acting.rig(pid, 1), local.glb(pid, 1, True)
    db.run("DELETE FROM jobs"); config.put("meshy_key", "")
    with pytest.raises(ValueError, match="Meshy API key"): film.order(pid, [1])
    config.put("meshy_key", "khoa-thu"); film.order(pid, [1]); film.order(pid, [1]); assert db.one("SELECT COUNT(*) n FROM jobs WHERE kind='film_model'")["n"] == 1
    j = go(); assert j["status"] == "queued" and j["attempts"] == 0 and len(calls) == 1 and calls[0][1].endswith("/v2/multi-image-to-3d")
    b = calls[0][2]["json"]; assert len(b["image_urls"]) == 4 and b["enable_pbr"] and b["texture_resolution"] == "4k" and b["texture_model"] == "meshy-7"
    assert activity.public()["projects"][pid]["next"]["work"].startswith("Làm nhân vật bản đẹp")
    assert go()["status"] == "queued" and go()["attempts"] == 1 and "anh mo" in film.of(row())["error"] and not film.of(row())["asked"]  # Meshy từ chối: nói rõ
    n = len(calls); go(); assert len(calls) == n  # và không tự trả tiền lại
    film.order(pid, [1]); go(); go(); assert go()["status"] == "done"
    f = film.of(row()); assert f["on"] and sum(m == "POST" for m, *_ in calls) == 2
    new = local.glb(pid, 1, True); assert new != old and acting.rig(pid, 1)["eyes"] and cast.public(pid)["items"][0]["film"]["on"]
    p = gen.parts(new.read_bytes())[0]; assert len(p["pos"]) > 3 * 48 * 46 and p["bump"] and p["rough"]  # nhiều chi tiết hơn, có ảnh bề mặt
    arm = p["masks"][2]; xs = p["pos"][::3]; assert len(arm) == len(xs)  # dấu tay mượn từ bản của game, đúng chỗ
    far = min(xs); assert min(a for a, x in zip(arm, xs) if x < far * .85) > .5 and max(a for a, x in zip(arm, xs) if x > 0) < .1  # cả hai bản đều được quay mặt ra trước
    gen.unpack(new, tmp_path / "x.bin", True); assert b"\x89PNG" in (tmp_path / "x.bin").read_bytes()
    film.use(pid, 1, False); assert local.glb(pid, 1, True) == old and acting.rig(pid, 1) == game
    film.use(pid, 1, True); assert local.glb(pid, 1, True) == new


def test_cast_of_coming_films_is_offered_and_the_comic_follows(sea, monkeypatch):
    pid, *_ = sea; monkeypatch.setattr(acting, "rig", lambda *a, **k: acting.plain_rig())
    vid = video(pid); engine.job_script(vid); config.put("meshy_key", "k"); assert film.wanted(pid)[0] == 1 and film.public(pid)["need"] == film.wanted(pid)
    db.run("DELETE FROM jobs"); db.update("videos", vid, comic="wait"); d = comic.folder(vid); d.mkdir(parents=True); (d / "x.jpg").write_bytes(b"x")
    db.update("files", 1, film=json.dumps({"glb": "x.glb", "on": False})); film.use(pid, 1, True)
    assert 1 not in film.wanted(pid) and not d.exists() and db.one("SELECT 1 FROM jobs WHERE kind='comic' AND ref=?", vid)
