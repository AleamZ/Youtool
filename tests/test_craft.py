"""A story is planned, tested and read before it is accepted, and a bad plot can be thrown away."""
import json

import pytest

from app import acting, ai, chat, craft, db, engine
from test_acting import IDEA, PLOT, STORY, sea, video  # noqa: F401


def test_guides_are_shipped_without_their_commands():
    names = [*craft.IDEAS, *craft.PLOT, *craft.DRAFT, *craft.READER, *(f"genre-craft/references/{x}" for x in craft.PACKS), "genre-craft/references/mg-ya", "plot-structure/references/short-story-form"]
    for n in names:
        g = craft.guide(n); assert 500 < len(g) <= 7100 and "`story " not in g and "```" not in g, n
    assert "Daniel Dewhurst" in (craft.HOME / "LICENSE").read_text() and not list(craft.HOME.rglob("*.js"))


def test_a_plot_must_have_setbacks():
    craft.Plot.model_validate(PLOT)
    with pytest.raises(ValueError, match="quá dễ dàng"): craft.Plot.model_validate({**PLOT, "turns": [{**PLOT["turns"][0], "outcome": "yes"}] * 4})


def test_weak_story_is_rewritten_and_a_bad_plot_replaced(sea, monkeypatch):
    pid, asked, _ = sea; monkeypatch.setattr(acting, "rig", lambda *a: acting.plain_rig())
    was, marks = ai._call, [55, 90]
    def call(provider, system, prompt, schema, note, images=()):
        if note == "đọc thử truyện":
            asked.append((note, prompt, [])); return json.dumps({"score": marks.pop(0) if marks else 90, "stops_at": 1, "flaws": [{"shot": 1, "wrong": "Mở đầu chậm.", "fix": "Vào thẳng chuyện."}]})
        return was(provider, system, prompt, schema, note, images)
    monkeypatch.setattr(ai, "_call", call)
    vid = video(pid); db.update("videos", vid, angle="Đèn tắt giữa hội. Yêu cầu của chủ kênh: có con mèo"); engine.job_script(vid)
    notes = [n for n, *_ in asked if n.startswith(("Lead", "chỉnh dựng", "đóng gói")) is False]; assert notes == ["ý tưởng truyện", "cốt truyện", "truyện 3D", "duyệt nội dung", "đọc thử truyện", "sửa truyện 3D", "duyệt nội dung"]
    q = {n: p for n, p, _ in asked}; assert "what-if" in q["ý tưởng truyện"].lower() and "Comedy Craft" in q["cốt truyện"] and "CỐT TRUYỆN ĐÃ CHỐT" in q["truyện 3D"] and "Mở đầu chậm. Sửa: Vào thẳng chuyện." in q["sửa truyện 3D"]
    m = json.loads(db.one("SELECT script FROM videos WHERE id=?", vid)["script"])["main"]; assert m["plot"]["title"] == "Đèn sợ tối" and m["plot"]["genre"] == "comedy"
    # sửa tay hoặc sửa theo lời nhắn vẫn giữ cốt truyện
    engine.edit_video(vid, "", {"title": "Tên khác", "description": "", "tags": [], "thumbnail_text": "Đèn"}); assert "plot" in db.one("SELECT script FROM videos WHERE id=?", vid)["script"]
    asked.clear(); engine.rewrite(vid, "vui hơn"); assert "ý tưởng truyện" not in [n for n, *_ in asked]
    # truyện dở: viết khác hẳn, bản cũ giữ tới khi có bản mới
    db.run("DELETE FROM jobs"); before = db.one("SELECT script FROM videos WHERE id=?", vid)["script"]; asked.clear()
    assert "cốt truyện mới" in chat.perform({**dict.fromkeys(("key", "title", "text", "value", "format"), ""), "do": "video_replot", "id": vid}, engine.desk(pid=pid))
    assert db.one("SELECT script FROM videos WHERE id=?", vid)["script"] == before and db.one("SELECT 1 FROM jobs WHERE kind='replot' AND ref=?", vid)
    j = engine.claim(False); assert j['kind'] == 'replot'; engine.execute(j); assert db.one('SELECT status FROM jobs WHERE id=?', j['id'])['status'] == 'done'; q = {n: p for n, p, _ in asked}
    assert "truyen_bi_che_tren_video_nay" in q["ý tưởng truyện"] and "Gaya phải giữ" in q["cốt truyện"] and "có con mèo" in q["truyện 3D"] and "Đèn tắt giữa hội" not in q["truyện 3D"]
    v = db.one("SELECT * FROM videos WHERE id=?", vid); assert v["replot"] == "" and v["status"] == "scripted" and v["approved"] == 0


def test_every_kind_of_job_can_run():
    from app import activity
    assert set(activity.WORK) <= set(engine.JOBS), set(activity.WORK) - set(engine.JOBS)
