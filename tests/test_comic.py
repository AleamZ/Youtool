"""The comic the owner looks at before a video is filmed."""
import json
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app import acting, activity, ai, chat, comic, config, db, engine, local, main, media, phases, unity, voice
from test_acting import sea, video  # noqa: F401


def paint(clips, *_):
    """Stands in for Unity: a round head where the camera really sees each actor."""
    for c in clips:
        d = Path(c["folder"]); d.mkdir(parents=True); W, H = c["width"], c["height"]
        assert c["frames"] == 1 and len(c["camera"]) == 7 and all(len(a["f"]) == len(acting.CHANNELS) for a in c["actors"])
        im = Image.linear_gradient("L").resize((W, H)); im = Image.merge("RGB", (im.point(lambda v: v // 3 + 20), im.point(lambda v: v // 2 + 90), im.point(lambda v: 200 - v // 4))); dr = ImageDraw.Draw(im)
        for a in c["actors"]:
            h = a["height"]; x, y, z = a["f"][:3]; tall = H > W
            for half, lo, hi, col in ((.13, 0, .6, (240, 120, 150)), (a["head"], a["neck"], 1, (250, 215, 190))):
                if b := acting._seen(c["camera"], (x, y, z), half * h, lo * h, hi * h, tall): dr.ellipse(((b[0] + 1) / 2 * W, (1 - b[3]) / 2 * H, (b[1] + 1) / 2 * W, (1 - b[2]) / 2 * H), fill=col, outline=(90, 50, 60), width=5)
        im.save(d / "f_0001.jpg")


@pytest.fixture
def drawn(sea, tmp_path, monkeypatch):
    monkeypatch.setattr(local, "glb", lambda pid, n, rig=False: Path(f"{n}.glb")); monkeypatch.setattr(local, "glbs", lambda *a: None); monkeypatch.setattr(media, "_bin", lambda *a: "x")
    monkeypatch.setattr(acting, "rig", lambda pid, n, again=False: {**acting.plain_rig((.5, 1, .4)), "body": "mermaid"})
    shots = []; monkeypatch.setattr(unity, "render", lambda clips, *a: (shots.append(len(clips)), paint(clips)))
    monkeypatch.setattr(voice, "speak", lambda *a, **k: pytest.fail("chưa xem truyện thì không đọc lời"))
    config.put("comic_first", True)
    return sea[0], shots


def jobs(vid): return [j["kind"] for j in db.q("SELECT kind FROM jobs WHERE ref=? AND status='queued' AND kind IN('comic','render')", vid)]
def go(lane=True):
    while j := engine.claim(lane): engine.execute(j)
def row(vid): return db.one("SELECT * FROM videos WHERE id=?", vid)


def test_nothing_is_filmed_before_the_owner_says_so(drawn):
    pid, shots = drawn; vid = video(pid); engine.job_script(vid)
    assert jobs(vid) == ["comic"]; go(); v = main.video(vid)
    assert row(vid)["status"] == "scripted" and v["see"] and all(v["panels"]) and len(v["panels"]) == 2 and not v["drawing"] and shots == [2]
    im = Image.open(comic.file(vid, v["panels"][0])); assert im.size == (720, 1280)
    assert main.comic_panel(vid, v["panels"][0]).status_code == 200
    with pytest.raises(ValueError): comic.file(vid, "../../x")
    a = activity.public()["projects"][pid]; assert a["you"] == [{"text": f"Xem truyện tranh: {row(vid)['title']}", "video": vid}] and "chờ bạn xem" in activity.hold(db.one("SELECT * FROM projects WHERE id=?", pid))["text"]
    db.enqueue("render", vid); go(); engine.tick(); assert not jobs(vid) and row(vid)["status"] == "scripted"  # không đường nào lách qua được
    with pytest.raises(ValueError, match="Dựng video"): engine.rush_video(vid)
    # sửa một cảnh: chỉ khung đó được vẽ lại, và lại chờ xem
    s = json.loads(row(vid)["script"])["main"]; sc = [dict(x) for x in s["scenes"]]; sc[1]["narration"] = "Ôi, đèn sáng lại rồi!"
    engine.edit_video(vid, "", {"scenes": sc}); assert jobs(vid) == ["comic"] and not main.video(vid)["see"]
    with pytest.raises(ValueError, match="chưa vẽ xong"): engine.film_comic(vid)
    go(); w = main.video(vid); assert shots == [2, 1] and w["see"] and w["panels"][0] == v["panels"][0] and w["panels"][1] != v["panels"][1] and len(list(comic.folder(vid).glob("*.jpg"))) == 2
    # chat cũng đồng ý được
    assert "xếp để dựng" in chat.perform({**dict.fromkeys(("key", "title", "text", "value", "format"), ""), "do": "comic_ok", "id": vid}, engine.desk(pid=pid))
    assert jobs(vid) == ["render"] and row(vid)["comic"] == "ok"
    with pytest.raises(ValueError, match="đã được xếp"): engine.film_comic(vid)
    engine.cancel_video(vid); assert not comic.folder(vid).exists()


def test_switch_and_old_videos(drawn):
    pid, shots = drawn; vid = video(pid); engine.job_script(vid); go()
    config.put("comic_first", False); engine.tick(); assert jobs(vid) == ["render"]  # tắt thì dựng luôn
    config.put("comic_first", True); db.run("DELETE FROM jobs")
    # phim đã dựng: vẽ truyện để xem, rồi dựng lại, giữ giọng đọc
    db.update("videos", vid, status="ready", comic="ok", approved=1); db.run("INSERT INTO outputs(video_id,language,kind) VALUES(?,'vi','main')", vid)
    work = engine.workdir(vid, "vi"); work.mkdir(parents=True); (work / "s00.mkv").write_text("x"); (work / "a00.mp3").write_text("x")
    engine.draw_comic(vid); go(); assert row(vid)["status"] == "ready" and row(vid)["approved"] == 1
    engine.film_comic(vid); assert jobs(vid) == ["render"] and row(vid)["approved"] == 0 and not (work / "s00.mkv").exists() and (work / "a00.mp3").exists() and not db.q("SELECT 1 FROM outputs WHERE video_id=?", vid)


def test_plain_scenes_and_failure(drawn, monkeypatch):
    pid, _ = drawn
    base = {"narration": "Một câu đọc.", "heading": "Tiêu đề", "points": ["a", "b"], "stat": "42", "bars": [{"label": "A", "value": 2}], "objects": [], "video_prompt": "biển đêm"}
    s = {"scenes": [{**base, "visual": k} for k in ("title", "points", "stat", "bars", "quote", "ai_image", "asset")]}
    comic.draw(77, s, "long", "vi", pid); assert all(comic.panels(77, s, "long", "vi"))
    vid = video(pid); engine.job_script(vid)
    def half(clips, *a):
        paint(clips[:1]); e = unity.UnityError("Unity chưa có giấy phép. x"); e.wait = 605; raise e
    monkeypatch.setattr(unity, "render", half); go()
    v = main.video(vid); assert [bool(p) for p in v["panels"]] == [True, False] and v["drawing"] and not v["see"] and db.one("SELECT run_at FROM jobs WHERE ref=? AND kind='comic'", vid)["run_at"] > time.time() + 500


def test_still_shows_whoever_speaks():
    g = {**acting.plain_rig((.55, 1, .4)), "body": "mermaid"}
    who = lambda n, a, b, h=1.2: {"name": n, "model": 1, "height": h, "start": a, "end": b, "actions": ["talk"], "look_at": "camera", "voice": "girl"}
    for cam, tall, cast in (("close", False, [who("A", "off_left", "off_right")]), ("wide", True, [who("A", "off_left", "off_right", .8), who("B", "center", "center", .8)]), ("close", False, [who("A", "off_right", "center"), who("B", "left", "left")])):
        act = {"n": 1, "camera": cam, "focus": "A", "speaker": "A", "cast": cast, "pause": .3, "place": {"kind": "underwater", "light": "day", "pieces": [], "scatter": []}, "things": []}
        p = acting.perform(act, {1: g}, 3.5, tall)
        spec = {"frames": p["frames"], "width": 9 if tall else 16, "height": 16 if tall else 9, "camera": p["camera"], "actors": [{"height": c["height"], "f": f, **{k: g[k] for k in ("waist", "neck", "neckX", "head", "eyes", "mouth")}} for c, f in zip(cast, p["cast"])]}
        s = comic._still(spec, act); box, seen, _ = comic._heads(s["camera"], s["actors"], tall)[0]; assert seen > .6, cam
        # lời không đè lên mặt người nói
        size = (720, 1280) if tall else (1280, 720); im = Image.new("RGB", size, (90, 150, 190)); x = int((box[0] + box[2]) / 2 * size[0]); y = int((box[1] + box[3]) / 2 * size[1])
        out = comic._talk(im, {"act": act, "narration": "Ôi, đèn lại tắt rồi, mọi người ơi!"}, s, "vi"); assert out.getpixel((min(size[0] - 1, max(0, x)), y)) == (90, 150, 190)


def test_still_is_not_taken_mid_swim_and_sad_lines_do_not_smile():
    g = {**acting.plain_rig((.55, 1, .4)), "body": "mermaid", "mouth": [0, .7, .04]}
    cast = [{"name": "A", "model": 1, "height": 1.2, "start": "center", "end": "back_left", "actions": ["talk"], "look_at": "camera", "voice": "girl"}]
    act = {"n": 1, "camera": "wide", "focus": "A", "speaker": "A", "cast": cast, "pause": .3, "place": {"kind": "underwater", "light": "day", "pieces": [], "scatter": []}, "things": []}
    N, C = len(acting.CHANNELS), acting.CHANNELS
    def still(a):
        p = acting.perform(a, {1: g}, 5, False, [(.5, .2, 1.0)] * 140)
        return dict(zip(C, comic._still({"frames": p["frames"], "width": 16, "height": 9, "camera": p["camera"], "actors": [{"height": 1.2, "f": p["cast"][0], **{k: g[k] for k in ("body", "waist", "neck", "neckX", "head", "eyes", "mouth")}}]}, a)["actors"][0]["f"]))
    s = still(act); assert abs(s["pitch"]) < 25 and abs(s["roll"]) < 25 and s["smile"] > 0
    assert still({**act, "cast": [{**cast[0], "actions": ["sad", "talk"]}]})["smile"] < -.3
