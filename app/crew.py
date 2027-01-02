"""The studio: every AI call is done by one role with its own job and skills. A Lead signs off everyday matters, the owner (CEO) the important ones."""
import json
import re
import tempfile
import time
from pathlib import Path

from PIL import Image
from pydantic import Field

from . import activity, ai, config, db
from .acting import Camera
from .schemas import Cuts, M, Package, SkillDraft, Verdict

# Việc của từng vai: (mã, tên việc, các ghi chú trong ai.ask thuộc việc đó). Ghi chú dài nhất khớp thì thắng.
ROLES = {
    "lead": ("Trưởng nhóm (Lead)", "Nhận mục tiêu từ CEO, giao việc, duyệt việc hằng ngày của cả đội và trả lời CEO trong khung chat. Việc quan trọng thì trình CEO.",
             [("duyet", "Duyệt việc của đội", ("Lead duyệt",)), ("chat", "Trả lời CEO trong chat", ("chat",))]),
    "planner": ("Chiến lược", "Lập chiến lược, chọn ý tưởng video và chia kế hoạch thành các phase.",
                [("chienluoc", "Chiến lược", ("chiến lược",)), ("ytuong", "Ý tưởng video", ("ý tưởng",)), ("kehoach", "Kế hoạch dự án", ("kế hoạch dự án",))]),
    "researcher": ("Nghiên cứu", "Tìm dữ kiện có nguồn, đọc tài liệu và thư mục của sản phẩm, ghi lại cho cả đội dùng.",
                   [("nguon", "Tìm nguồn trên web", ("nghiên cứu",)), ("buoc", "Làm bước nghiên cứu", ("bước dự án",)), ("tailieu", "Đọc tư liệu của sản phẩm", ("chọn file để đọc", "đọc tài liệu", "xem ảnh", "xem clip"))]),
    "writer": ("Biên kịch", "Viết kịch bản, lời đọc, cốt truyện và lời thoại.",
               [("kichban", "Kịch bản có người dẫn", ("kịch bản", "sửa kịch bản")), ("cottruyen", "Ý tưởng và cốt truyện phim", ("ý tưởng truyện", "cốt truyện", "dàn ý phim dài")), ("truyen", "Cảnh và lời thoại phim", ("truyện 3D", "sửa truyện 3D"))]),
    "qc": ("Kiểm duyệt", "Chấm kịch bản: đúng sự thật, đúng chính sách, đủ hay. Chưa đạt thì trả lại.",
           [("cham", "Chấm kịch bản", ("duyệt nội dung",)), ("docthu", "Đọc thử truyện", ("đọc thử truyện",))]),
    "artist": ("Họa sĩ", "Nhận ra nhân vật, chỉnh khuôn mặt, vẽ truyện tranh xem trước.",
               [("nhanvat", "Nhận ra và đọc dáng nhân vật", ("nhận ra mô hình 3D", "đọc dáng nhân vật", "đọc mắt nhân vật"))]),
    "editor": ("Editor", "Chỉnh nhịp hình, chữ trên hình và góc máy từng cảnh, rồi dựng thành video.", [("dung", "Chỉnh cảnh trước khi dựng", ("chỉnh dựng",))]),
    "seo": ("SEO và đăng bài", "Đặt tiêu đề, chữ ảnh bìa, mô tả, thẻ và đăng theo lịch.", [("donggoi", "Tiêu đề, ảnh bìa, mô tả", ("đóng gói",))]),
    "translator": ("Bản địa hóa", "Chuyển kịch bản sang từng ngôn ngữ cho tự nhiên.", [("dich", "Bản dịch", ("bản địa hóa",))]),
    "analyst": ("Phân tích số liệu", "Lấy số liệu kênh và viết báo cáo hằng ngày cho CEO.", [("baocao", "Báo cáo ngày", ("báo cáo ngày",))]),
}
JOB_ROLE = {"script": "writer", "replot": "writer", "comic": "artist", "film_model": "artist", "render": "editor", "publish": "seo", "channel_info": "seo", "strategy": "planner", "project_strategy": "planner",
            "project_plan": "planner", "ideas": "planner", "project_step": "researcher", "folder_scan": "researcher", "folder_look": "researcher", "stats": "analyst", "report": "analyst", "lead_comic": "lead", "lead_post": "lead"}
REST = ("editor", "seo")  # vai cho nghỉ được: thiếu họ thì video vẫn ra như trước
MATTERS = {  # việc cần duyệt: (tên, người duyệt mặc định)
    "strategy": ("Chiến lược mới hoặc đổi hướng", "ceo"), "plan": ("Kế hoạch theo phase", "lead"), "ideas": ("Danh sách ý tưởng video", "lead"),
    "script": ("Kịch bản", "lead"), "comic": ("Truyện tranh, trước khi dựng phim", "ceo"), "publish": ("Video, trước khi đăng", "lead")}
WHO = {"strategy": ("ceo", "lead", "none"), "plan": ("ceo", "lead", "none"), "ideas": ("ceo", "lead", "none"), "script": ("lead", "none"), "comic": ("ceo", "lead", "none"), "publish": ("ceo", "lead", "none")}
SKILL, TOTAL, MOST = 8000, 16000, 20  # ký tự một skill, ký tự các skill đang bật của một vai, số skill
STARTERS = Path(__file__).with_name("crew_skills")


# ---- ai làm việc gì -----------------------------------------------------------------
def task_of(note: str) -> tuple[str, str] | None:
    """(role, task) for the note an AI call carries."""
    hit = [(len(p), r, t[0]) for r, (_, _, tasks) in ROLES.items() for t in tasks for p in t[2] if note.startswith(p)]
    return max(hit)[1:] if hit else None


def settings() -> dict:
    return config.get("crew") or {}


def must(role: str) -> str:
    if role not in ROLES:
        raise ValueError("Đội không có vai này")
    return role


def on(role: str) -> bool:
    return role not in REST or settings().get(role, {}).get("on", True)


def skills(role: str, every=True) -> list[dict]:
    out = db.q("SELECT * FROM skills WHERE role=? " + ("" if every else "AND on_=1 ") + "ORDER BY id", role)
    for s in out:
        s["tasks"] = db.loads(s["tasks"], [])
    return out


def brief(note: str, system: str, prompt: str) -> tuple[str, str]:
    """The same request, with the role's job in the system text and its skills ahead of the work. Skills stay out of the system text, which some brains pass on the command line."""
    at = task_of(note)
    if not at:
        return system, prompt
    role, task = at
    name, job, _ = ROLES[role]
    system += f"\n\nVAI CỦA BẠN TRONG ĐỘI: {name}. {settings().get(role, {}).get('job') or job}"
    use = [s for s in skills(role, False) if not s["tasks"] or task in s["tasks"]]
    if use:
        prompt = ("SKILL CỦA BẠN, do CEO giao. Làm theo khi hợp với việc dưới đây; không được trái nguyên tắc bắt buộc, yêu cầu của CEO hay khuôn dữ liệu phải trả về:\n<skill>\n"
                  + "\n\n".join(f"## {s['name']}\n{s['text']}" for s in use) + "\n</skill>\n\n" + prompt)
    return system, prompt


def brain(note: str, provider: str) -> dict:
    """Settings that differ for this role: its own model. In the chat the owner picks the model there."""
    at = task_of(note)
    m = settings().get(at[0], {}).get("models", {}).get(provider) if at and note != "chat" else ""
    return {("claude" if provider == "claude_agent" else provider) + "_model": m} if m else {}


# ---- skill --------------------------------------------------------------------------
def front(text: str) -> dict:
    """name, description and body of a SKILL.md; a plain text has only a body."""
    m = re.match(r"\s*---\s*\n(.*?)\n---\s*\n?(.*)", text, re.S)
    if not m:
        return {"text": text.strip()}
    head = dict(re.findall(r"^(name|description):\s*[\"']?(.*?)[\"']?\s*$", m[1], re.M))
    return {"text": m[2].strip(), "name": head.get("name", ""), "about": head.get("description", "")}


def save_skill(role: str, name: str, text: str, about="", tasks=(), on_=True, sid=None) -> int:
    f = front(text)
    name, about, text = " ".join((name or f.get("name", "")).split())[:80], " ".join((about or f.get("about", "")).split())[:300], f["text"]
    tasks = [t[0] for t in ROLES[must(role)][2] if t[0] in tasks]
    if not name or not text:
        raise ValueError("Skill cần có tên và nội dung")
    if len(text) > SKILL:
        raise ValueError(f"Mỗi skill tối đa {SKILL} ký tự, bản này {len(text)}. Hãy chia nhỏ")
    rest = [s for s in skills(role) if s["id"] != sid]
    if len(rest) >= MOST:
        raise ValueError(f"Mỗi vai tối đa {MOST} skill")
    if on_ and sum(len(s["text"]) for s in rest if s["on_"]) + len(text) > TOTAL:
        raise ValueError(f"Các skill đang bật của một vai tối đa {TOTAL} ký tự, vì mỗi lần làm việc AI đọc lại hết. Hãy tắt bớt skill khác")
    row = dict(name=name, about=about, text=text, tasks=json.dumps(tasks), on_=int(on_), updated=time.time())
    if sid:
        if not db.one("SELECT 1 FROM skills WHERE id=? AND role=?", sid, role):
            raise ValueError("Không có skill này")
        db.update("skills", sid, **row)
        return sid
    return db.insert("skills", role=role, **row)


def drop_skill(role: str, sid: int):
    if not db.run("DELETE FROM skills WHERE id=? AND role=?", sid, must(role)):
        raise ValueError("Không có skill này")


def draft_skill(role: str, want: str) -> dict:
    """Written by the Lead from a few words; nothing is kept until the owner saves it."""
    if not want.strip():
        raise ValueError("Hãy ghi bạn muốn vai này làm được gì")
    if config.get("ai_provider") in ("none", "mcp", "demo"):
        raise ValueError("Hãy chọn một bộ não AI ở trang Cài đặt trước")
    from . import engine
    name, job, tasks = ROLES[must(role)]
    d = ai.ask(SkillDraft, engine.RULES, f"Viết một skill cho vai '{name}' ({job}) trong đội làm video YouTube. CEO muốn: {want[:2000]}\n"
               "Skill là hướng dẫn nghề ngắn mà vai này đọc trước mỗi lần làm việc: khi nào dùng, làm từng bước thế nào, tiêu chuẩn đạt, lỗi cần tránh, một ví dụ ngắn nếu giúp hiểu. "
               "Cụ thể, kiểm tra được, không lời chung chung, dưới 350 từ. Chỉ yêu cầu điều vai này làm được bằng chữ trong các việc của họ; không nhắc tới file, công cụ hay phần mềm họ không có.\n"
               + engine.data({"cac_viec": [t[1] for t in tasks], "skill_da_co": [s["name"] for s in skills(role)]}), "viết skill")
    return d.model_dump()


def seed():
    """The starter skills, once each: what the owner changed or deleted stays that way."""
    had = config.get("crew_seeded") or []
    for f in sorted(STARTERS.glob("*.md")):
        if f.stem not in had and f.stem in ROLES:
            save_skill(f.stem, "", f.read_text(encoding="utf-8"))
            had.append(f.stem)
    config.put("crew_seeded", had)


def save_role(role: str, **new):
    """job: '' goes back to the original text. model: '' follows the common one of the chosen brain."""
    all_, mine = settings(), settings().get(must(role), {})
    if new.get("on") is not None:
        if role not in REST and not new["on"]:
            raise ValueError("Vai này không cho nghỉ được, video cần họ")
        mine["on"] = bool(new["on"])
    if new.get("job") is not None:
        if len(new["job"]) > 1500:
            raise ValueError("Mô tả công việc tối đa 1500 ký tự")
        mine["job"] = "" if new["job"].strip() == ROLES[role][1] else new["job"].strip()
    if new.get("model") is not None:
        mine["models"] = {**mine.get("models", {}), config.get("ai_provider"): new["model"].strip()[:120]}
    config.put("crew", {**all_, role: mine})


# ---- ai duyệt việc gì ------------------------------------------------------------------
def thinking() -> bool:
    return config.get("ai_provider") not in ("none", "mcp", "demo")


def gate(matter: str) -> str:
    """ceo | lead | none. Two of them are older settings, which stay the truth: a choice made there counts here."""
    who = (config.get("gates") or {}).get(matter, MATTERS[matter][1])
    if matter == "publish":
        who = "ceo" if config.get("require_approval") else "lead" if who == "ceo" else who
    if matter == "comic":
        who = "none" if not config.get("comic_first") else "ceo" if who == "none" else who
    if thinking() or matter == "publish" and who == "ceo":
        return who
    return "ceo" if matter == "comic" and who != "none" else "none"  # không có AI trong máy thì không có Lead


def set_gate(matter: str, who: str):
    if matter not in MATTERS or who not in WHO[matter]:
        raise ValueError("Không đặt được người duyệt này")
    config.put("gates", {**(config.get("gates") or {}), matter: who})
    if matter == "publish":
        config.put("require_approval", who == "ceo")
        config.put("mode_chosen", True)
    if matter == "comic":
        config.put("comic_first", who != "none")


def synced(key: str, value):
    """The owner used the older switch for posting or comics."""
    if key == "comic_first":
        set_gate("comic", "ceo" if value else "none")
    if key == "require_approval":
        set_gate("publish", "ceo" if value else "lead")


def _place(ch) -> dict:
    from . import engine
    return {"channel_id": engine.key(ch), "project_id": engine.pkey(ch)}


def record(matter, ch, title, status, note="", by="lead", ref=None, payload=None) -> int:
    """status: wait (for the CEO) | ok | no | up (the Lead wants the CEO to see the finished video)."""
    return db.insert("approvals", matter=matter, ref=ref, title=title[:200], status=status, note=note[:1500], by_=by, payload=json.dumps(payload, ensure_ascii=False) if payload else None,
                     decided=None if status == "wait" else time.time(), **_place(ch))


def waiting(matter, ch=None, ref=None) -> dict | None:
    if ref:
        return db.one("SELECT * FROM approvals WHERE matter=? AND ref=? AND status='wait' ORDER BY id DESC LIMIT 1", matter, ref)
    p = _place(ch)
    return db.one("SELECT * FROM approvals WHERE matter=? AND channel_id IS ? AND project_id IS ? AND status='wait' ORDER BY id DESC LIMIT 1", matter, p["channel_id"], p["project_id"])


def ask_ceo(matter, ch, title, note="", ref=None, payload=None):
    from . import engine
    if old := waiting(matter, ch, ref):  # bản mới thay bản chưa ai xem
        db.run("DELETE FROM approvals WHERE id=?", old["id"])
    record(matter, ch, title, "wait", note, ref=ref, payload=payload)
    what = MATTERS[matter][0].lower()
    db.log(f"Trình CEO duyệt {what}{engine.at(ch)}: {title}")
    engine.tell(f"Cần bạn duyệt {what}{engine.at(ch)}: {title}" + (f"\nLead: {note}" if note else ""))


def ceo_did(matter, v, ok=True, note=""):
    """The owner decided on a video itself; closes what waited for that."""
    from . import engine
    if not db.run("UPDATE approvals SET status=?,by_='ceo',decided=? WHERE matter=? AND ref=? AND status='wait'", "ok" if ok else "no", time.time(), matter, v["id"]):
        record(matter, engine.desk_of(v), v["title"], "ok" if ok else "no", note, "ceo", v["id"])


def returned(matter, ch) -> str:
    """What the CEO sent back here, for whoever does it again."""
    from . import engine
    p = _place(ch)
    rows = db.q("SELECT title,note FROM approvals WHERE matter=? AND channel_id IS ? AND project_id IS ? AND by_='ceo' AND status='no' AND decided>? ORDER BY id DESC LIMIT 3", matter, p["channel_id"], p["project_id"], time.time() - 60 * 86400)
    return "\nCEO đã trả lại các bản trước, mới nhất ở đầu. Bản mới phải khác và sửa đúng điều họ nói:\n" + engine.data([{"ban": r["title"], "ly_do": r["note"] or "không nêu"} for r in rows]) if rows else ""


def _lead(matter, ch, what: str, work, images=()) -> Verdict:
    """The Lead looks at a summary, never at the whole work, so a sign-off stays cheap."""
    from . import engine
    p = engine.proj(ch)
    said = db.q("SELECT matter,title,status,note FROM approvals WHERE by_='ceo' AND note!='' AND channel_id IS ? ORDER BY id DESC LIMIT 8", engine.key(ch))
    return ai.ask(Verdict, engine.rules(p), what + " Duyệt (ok=true) khi dùng được và hợp mục tiêu, đừng trả lại vì chuyện sở thích. Trả lại thì fix ghi rõ phải sửa gì. "
                  "ceo=true chỉ khi việc vượt quyền bạn: rủi ro pháp lý hoặc bản quyền, ảnh hưởng thương hiệu, chi tiền, trái ý CEO đã nói, hoặc đổi hướng kênh.\n"
                  + engine.data({"du_an": p and {"ten": p["name"], "mo_ta": p["brief"][:800], "khan_gia": p["audience"]}, "muc_tieu": [g["text"] for g in engine.goals(ch)], "dieu_cam": engine.cfg(ch, "forbidden"),
                                 "ceo_tung_noi": [{"viec": MATTERS[r["matter"]][0], "ve": r["title"], "duyet": r["status"] == "ok", "loi": r["note"]} for r in said], "can_duyet": work}),
                  "Lead duyệt " + MATTERS[matter][0].lower(), **({"images": list(images)} if images else {}))


def _try(matter, ch, what, work) -> Verdict | None:
    """None when the Lead can't be reached: finished work is not thrown away for a missing signature."""
    try:
        return _lead(matter, ch, what, work)
    except Exception as e:  # kể cả hết lượt: bài đã làm xong, đã qua kiểm duyệt
        db.log(f"Lead chưa xem được {MATTERS[matter][0].lower()}, dùng luôn bản của đội: {str(e)[:200]}", "warn")
        return None


def clear(matter, ch, title, made, again, show):
    """Takes finished work to whoever signs it. Returns what may be used now, or None when it waits for the CEO.
    made: a validated model. again(notes): makes it once more. show(made): what the Lead reads."""
    from . import engine
    who = gate(matter)
    if who == "none":
        return made
    if who == "ceo":
        return ask_ceo(matter, ch, title(made), payload=made.model_dump())
    v = _try(matter, ch, f"Đội vừa làm xong: {MATTERS[matter][0].lower()}.", show(made))
    if v and v.ceo:
        return ask_ceo(matter, ch, title(made), v.reason, payload=made.model_dump())
    if v:
        record(matter, ch, title(made), "ok" if v.ok else "no", v.reason if v.ok else v.fix or v.reason)
    if v and v.ok and v.drop and matter == "ideas" and len(left := [x for n, x in enumerate(made.ideas, 1) if n not in v.drop]):
        made.ideas = left
    if v and not v.ok:
        made = again("\nTrưởng nhóm trả lại bản trước. Làm lại và sửa đúng điều này: " + (v.fix or v.reason) + "\n" + engine.data({"ban_truoc": made.model_dump()}))
    return made


def decide(aid: int, ok: bool, note: str = "") -> str:
    """The CEO's answer to what was brought to them."""
    from . import engine, phases
    from .schemas import Ideas, Plan, Strategy
    a = db.one("SELECT * FROM approvals WHERE id=? AND status='wait'", aid)
    if not a:
        raise ValueError("Việc này không còn chờ duyệt")
    if a["matter"] not in ("strategy", "plan", "ideas"):
        raise ValueError(f"Hãy mở video #{a['ref']} để xem rồi duyệt ở đó")
    if a["project_id"] and not db.one("SELECT 1 FROM projects WHERE id=? AND status!='closed'", a["project_id"]):
        db.update("approvals", aid, status="no", by_="ceo", decided=time.time())
        raise ValueError("Dự án này đã kết thúc")
    ch, d = engine.desk(a["channel_id"], a["project_id"]), db.loads(a["payload"], {})
    made = {"strategy": Strategy, "plan": Plan, "ideas": Ideas}[a["matter"]].model_validate(d)
    if not db.run("UPDATE approvals SET status=?,by_='ceo',decided=?,note=? WHERE id=? AND status='wait'", "ok" if ok else "no", time.time(), note.strip()[:1500], aid):
        raise ValueError("Việc này vừa được quyết ở nơi khác")
    if ok:
        {"strategy": lambda: engine.set_strategy(made, False, ch), "plan": lambda: phases.replace(a["project_id"], made), "ideas": lambda: engine.put_ideas(made, ch)}[a["matter"]]()
        return f"Đã duyệt: {a['title']}"
    c = engine.campaign(ch)
    job = {"strategy": engine.strategy_job(ch), "plan": ("project_plan", a["project_id"]), "ideas": ("ideas", c and c["id"])}[a["matter"]]
    db.enqueue(*job)
    db.log(f"CEO trả lại {MATTERS[a['matter']][0].lower()}{engine.at(ch)}" + (f": {note.strip()[:300]}" if note.strip() else ""))
    return "Đã trả lại, đội làm bản khác"


# ---- duyệt từng video ---------------------------------------------------------------------
def sign_script(v, s: dict, r, redo) -> tuple:
    """The Lead's look at a script that passed the checks. redo(fix) writes it once more, None for films, which cost too much to write again here."""
    from . import engine
    ch = engine.desk_of(v)
    if gate("script") != "lead":
        return s, r
    n, plot = s["scenes"], s.get("plot") or {}
    d = _try("script", ch, "Biên kịch đã viết xong, Kiểm duyệt đã cho qua. Xem bản tóm tắt.", {
        "tieu_de": s["title"], "kieu": v["format"], "so_canh": len(n), "diem_kiem_duyet": r.score, "gop_y_kiem_duyet": r.issues[:5], "mo_dau": [c["narration"][:200] for c in n[:3]], "ket": n[-1]["narration"][:200],
        **({"cot_truyen": plot["logline"], "dien_bien": [t["happens"][:160] for t in plot["turns"]], "ket_phim": plot["ending"][:200]} if plot else {"cac_canh": [c["heading"] or c["narration"][:60] for c in n[:25]]})})
    if not d:
        return s, r
    record("script", ch, s["title"], "up" if d.ceo else "ok" if d.ok else "no", d.reason if d.ok or d.ceo else d.fix or d.reason, ref=v["id"])
    if d.ok or d.ceo or not redo:
        return s, r
    try:
        new, r2 = redo(d.fix or d.reason)
        return (new, r2) if r2.ok else (s, r)  # bản viết lại hỏng thì giữ bản đã qua kiểm duyệt
    except Exception as e:
        db.log(f"Chưa viết lại được theo ý Lead, giữ bản đã qua kiểm duyệt: {str(e)[:200]}", "warn")
        return s, r


class Shot(M):
    scene: int = Field(description="Số cảnh")
    camera: Camera
    light: str = Field(description="day, dusk, night, hoặc '' để giữ nguyên")


class Shots(M):
    shots: list[Shot] = Field(description="Chỉ những cảnh cần đổi máy quay hoặc ánh sáng")


def polish(v, s: dict) -> dict:
    """Editor, then SEO. Both are extras: whatever goes wrong here, the script they were given is used."""
    from . import engine
    if not thinking():
        return s
    for role, step in (("editor", _cut), ("seo", _pack)):
        if on(role):
            try:
                s = step(v, s, engine.desk_of(v))
            except Exception as e:
                db.log(f"{ROLES[role][0]} chưa làm được phần của mình cho '{s['title']}', dùng bản trước đó: {str(e)[:200]}", "warn")
    return s


def _cut(v, s, ch) -> dict:
    from . import acting, engine
    from .schemas import Script
    p = engine.proj(ch)
    if s.get("story"):
        old = s["story"]["shots"]
        got = ai.ask(Shots, engine.rules(p), "Bạn dựng phim 3D này. Xem lại máy quay và ánh sáng từng cảnh để nhịp hình đổi đều, người nói được thấy mặt, cao trào được quay gần, giờ giấc khớp lời. Chỉ trả về cảnh cần đổi; đang ổn thì để trống.\n"
                     + engine.data([f"{i}. [{c['place']}; {c['camera']}; {c.get('light') or 'như bối cảnh'}; {len(c['cast'])} người] {c['speaker'] or 'Người kể'}: {c['narration'][:140]}" for i, c in enumerate(old, 1)]), "chỉnh dựng phim")
        new = [dict(c) for c in old]
        for x in got.shots:
            if 1 <= x.scene <= len(new):
                c = new[x.scene - 1]
                if x.camera != "two_shot" or len(c["cast"]) > 1:
                    c["camera"] = x.camera
                if x.light in ("day", "dusk", "night"):
                    c["light"] = x.light
        return {**acting.script({**s["story"], "shots": new}, v["project_id"]), "plot": s.get("plot")} if new != old else s
    got = ai.ask(Cuts, engine.rules(p), "Bạn dựng video này. Chỉnh chữ trên hình và kiểu thẻ chữ để mỗi cảnh một ý, chữ ngắn đọc kịp trong lúc nghe, hình đổi đều. Lời đọc giữ nguyên, không thêm dữ kiện hay con số không có trong lời đọc. Chỉ trả về cảnh cần đổi; đang ổn thì để trống.\n"
                 + engine.data([{"canh": i, "kieu": c["visual"], "chu": c["heading"], "cac_y": c["points"], "con_so": c["stat"], "loi_doc": c["narration"]} for i, c in enumerate(s["scenes"], 1)]), "chỉnh dựng video")
    new = [dict(c) for c in s["scenes"]]
    cards = ("title", "points", "stat", "quote")
    for x in got.cuts:
        if not 1 <= x.scene <= len(new):
            continue
        c = new[x.scene - 1]
        if x.heading.strip():
            c["heading"] = x.heading.strip()[:60]
        if c["visual"] in cards and (x.visual in ("title", "quote") or x.visual == "points" and 2 <= len(x.points) <= 4 or x.visual == "stat" and x.stat.strip() and _num(x.stat) in _num(c["narration"] + c["stat"])):
            c.update(visual=x.visual, points=x.points if x.visual == "points" else [], stat=x.stat.strip() if x.visual == "stat" else "")
    return Script.model_validate({**s, "scenes": new}).model_dump()


def _num(t: str) -> str:
    return re.sub(r"[^\d]", "", t)


def _pack(v, s, ch) -> dict:
    from . import engine
    p = engine.proj(ch)
    got = ai.ask(Package, engine.rules(p), f"Kịch bản đã chốt. Đặt tiêu đề, chữ ảnh bìa, mô tả và thẻ bằng {config.LANGS[engine.main_lang(ch)]} để đúng người muốn bấm và tìm thấy video, mà vẫn đúng với nội dung. Chữ ảnh bìa bổ sung cho tiêu đề, không lặp lại. Giữ các liên kết đang có trong mô tả.\n" + engine.LEARN
                 + engine.data({"hien_co": {k: s[k] for k in ("title", "thumbnail_text", "description", "tags")}, "kieu": v["format"], "tom_tat": (s.get("plot") or {}).get("logline") or [c["narration"][:160] for c in s["scenes"][:12]], "ket_qua": engine.performance(ch, 8)}), "đóng gói")
    new = {"title": got.title.strip(), "thumbnail_text": got.thumbnail_text.strip(), "description": got.description.strip()[:4900], "tags": [t.strip() for t in got.tags if t.strip()][:20]}
    if not 1 <= len(new["title"]) <= 100 or not 1 <= len(new["thumbnail_text"]) <= 80 or not new["description"]:
        return s
    return {**s, **new, **({"story": {**s["story"], **new}} if s.get("story") else {})}


def look_comic(v, s: dict, panels: list[Path]) -> Verdict:
    from . import engine
    pick = [panels[i * len(panels) // min(12, len(panels))] for i in range(min(12, len(panels)))]
    with tempfile.TemporaryDirectory() as d:
        ims = [Image.open(f).convert("RGB") for f in pick]
        for im in ims:
            im.thumbnail((420, 620))
        w, h = max(i.width for i in ims), max(i.height for i in ims)
        out = Image.new("RGB", (w * min(4, len(ims)), h * -(-len(ims) // 4)), "white")
        for n, im in enumerate(ims):
            out.paste(im, (n % 4 * w, n // 4 * h))
        out.save(Path(d) / "truyen.jpg", quality=85)
        return _lead("comic", engine.desk_of(v), f"Họa sĩ vẽ xong truyện tranh xem trước. Hình là {len(pick)} trên {len(panels)} khung, theo thứ tự. Xem hình có đúng chuyện, rõ nhân vật, không lỗi nặng, rồi cho dựng hay không.",
                     {"tieu_de": s["title"], "loi": [c["narration"][:120] for c in s["scenes"][:30]]}, [Path(d) / "truyen.jpg"])


def look_post(v, s: dict, o: dict) -> Verdict:
    from . import engine
    cover = [o["thumb_path"]] if o["thumb_path"] and Path(o["thumb_path"]).exists() else []
    return _lead("publish", engine.desk_of(v), "Video đã dựng xong và qua kiểm tra kỹ thuật" + (", hình là ảnh bìa" if cover else "") + ". Xem lần cuối trước khi lên kênh.",
                 {"tieu_de": o["title"], "mo_ta": o["description"][:900], "chu_anh_bia": s["thumbnail_text"], "dai_giay": o["duration"] and round(o["duration"]), "mo_dau": [c["narration"][:160] for c in s["scenes"][:3]]}, cover)


def posts() -> str:
    """SQL condition on videos that may be posted now."""
    return {"ceo": "AND approved=1", "lead": "AND approved>0", "none": ""}[gate("publish")] + " AND NOT EXISTS(SELECT 1 FROM approvals WHERE matter='publish' AND ref=videos.id AND status='wait')"


def needs_ceo(v) -> bool:
    """A finished video that only the owner can let through."""
    return v["status"] == "ready" and v["approved"] != 1 and not v["demo"] and (gate("publish") == "ceo" or bool(waiting("publish", ref=v["id"])))


# ---- cho trang quản lý -----------------------------------------------------------------------
def role_at(kind: str, step: str) -> str | None:
    at = task_of(step.removeprefix(activity.THINK)) if step.startswith(activity.THINK) else None
    return at[0] if at else JOB_ROLE.get(kind)


def who(kind: str, step: str) -> str:
    r = role_at(kind, step)
    return ROLES[r][0] if r else ""


def doing() -> dict:
    """{role: what it is on right now}"""
    out = {}
    for j in db.q("SELECT id,kind,ref FROM jobs WHERE status='running' ORDER BY updated"):
        step = activity.live.get(j["id"], {}).get("step", "")
        if role := role_at(j["kind"], step):
            about = activity._about(j["kind"], j["ref"])
            out[role] = (step.removeprefix(activity.THINK).capitalize() if step.startswith(activity.THINK) else activity.WORK.get(j["kind"], j["kind"])) + (f": {about}" if about else "")
    if db.one("SELECT 1 FROM chat WHERE state='working'"):
        out["lead"] = "Trả lời bạn trong khung chat"
    return out


def public(cid) -> dict:
    """Small enough for the page to ask for every few seconds; skill texts come with one role."""
    now, used = doing(), {}
    for u in db.q("SELECT note,units FROM usage WHERE day=? AND provider='ai'", config.today()):
        if at := task_of(u["note"]):
            n = used.setdefault(at[0], [0, 0])
            n[0], n[1] = n[0] + 1, n[1] + u["units"]
    have = {r["role"]: r["n"] for r in db.q("SELECT role,SUM(on_) n FROM skills GROUP BY role")}
    rows = db.q("SELECT * FROM approvals WHERE channel_id IS ? AND (status='wait' OR id IN(SELECT id FROM approvals WHERE channel_id IS ? AND status!='wait' ORDER BY id DESC LIMIT 30)) ORDER BY id DESC", cid, cid)
    wait = [{**{k: a[k] for k in ("id", "matter", "ref", "title", "note", "project_id", "created")}, "what": db.loads(a["payload"])} for a in rows if a["status"] == "wait" and a["payload"]]
    return {"team": [{"key": k, "name": n, "job": settings().get(k, {}).get("job") or j, "on": on(k), "now": now.get(k, ""), "calls": used.get(k, [0, 0])[0], "tokens": round(used.get(k, [0, 0])[1]), "skills": have.get(k) or 0} for k, (n, j, _) in ROLES.items()],
            "gates": [{"key": k, "name": n, "who": gate(k), "can": [w for w in WHO[k] if thinking() or w != "lead"]} for k, (n, _) in MATTERS.items()], "waiting": wait,
            "log": [{"what": MATTERS[a["matter"]][0], **{k: a[k] for k in ("id", "title", "status", "note", "project_id", "decided")}, "by": a["by_"], "video": a["ref"]} for a in rows if a["status"] != "wait"]}


def member(role: str) -> dict:
    n, j, tasks = ROLES[must(role)]
    mine, p = settings().get(role, {}), config.get("ai_provider")
    return {"key": role, "name": n, "job": mine.get("job") or j, "on": on(role), "rest": role in REST, "tasks": [{"key": t[0], "name": t[1]} for t in tasks], "model": mine.get("models", {}).get(p, ""),
            "model_key": {"claude_agent": "claude_model", "codex": "codex_model", "anthropic": "anthropic_model", "openai": "openai_model"}.get(p, ""),
            "skills": [{**{k: s[k] for k in ("id", "name", "about", "text", "tasks")}, "on": bool(s["on_"])} for s in skills(role)], "limit": SKILL, "total": TOTAL}
