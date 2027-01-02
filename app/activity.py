"""What the AI is doing right now, project by project, what waits and what needs the owner. Also how a running job is asked to stop."""
import threading
import time

from . import db

_me = threading.local()
live: dict[int, dict] = {}  # số việc -> bước đang làm và đã được yêu cầu dừng chưa

WORK = {"script": "Viết kịch bản", "replot": "Viết cốt truyện khác", "comic": "Vẽ truyện tranh", "render": "Dựng video", "film_model": "Làm nhân vật bản đẹp cho phim", "publish": "Đăng video", "project_strategy": "Lập chiến lược", "project_plan": "Lập kế hoạch", "project_step": "Nghiên cứu", "folder_scan": "Tìm file mới trong thư mục",
        "folder_look": "Đọc thư mục", "strategy": "Lập chiến lược kênh", "ideas": "Tìm ý tưởng video", "stats": "Lấy số liệu", "report": "Viết báo cáo", "lead_comic": "Lead xem truyện tranh", "lead_post": "Lead duyệt video trước khi đăng", "cleanup": "Dọn dẹp", "channel_info": "Cập nhật mô tả kênh"}
THINK = "AI đang nghĩ: "
CAST = {"chup": "Chụp nhân vật", "doc": "Xem dáng và khuôn mặt nhân vật", "quay": "Quay thử một cảnh"}


class Stopped(Exception):
    """The owner stopped this project; the job goes back to the queue as it was."""


def begin(j):
    _me.id = j["id"]
    live[j["id"]] = {"step": "", "stop": False}


def end():
    live.pop(getattr(_me, "id", None), None)
    _me.id = None


def say(step: str):
    """Names the step being worked on. Also the safe moment to stop, because nothing is half done here."""
    me = live.get(getattr(_me, "id", None))
    if me:
        if me["stop"]:
            raise Stopped()
        me["step"] = step


def project_of(kind, ref) -> int | None:
    kind = "render" if kind.startswith("lead_") else kind  # việc gắn với một video
    sql = {"script": "SELECT project_id p FROM videos WHERE id=?", "comic": "SELECT project_id p FROM videos WHERE id=?", "replot": "SELECT project_id p FROM videos WHERE id=?", "render": "SELECT project_id p FROM videos WHERE id=?", "publish": "SELECT v.project_id p FROM outputs o JOIN videos v ON v.id=o.video_id WHERE o.id=?",
           "film_model": "SELECT project_id p FROM files WHERE id=?", "project_step": "SELECT project_id p FROM steps WHERE id=?", "folder_scan": "SELECT project_id p FROM folders WHERE id=?", "folder_look": "SELECT project_id p FROM folders WHERE id=?",
           "ideas": "SELECT project_id p FROM campaigns WHERE id=?"}.get(kind)
    if kind in ("project_strategy", "project_plan"):
        return ref
    r = db.one(sql, ref) if sql else None
    return r["p"] if r else None


def halted() -> set[int]:
    return {p["id"] for p in db.q("SELECT id FROM projects WHERE status='paused'")}


def stop(pid: int | None = None):
    """Ask running jobs to stop at their next safe moment: those of one project, or all. An upload in progress is always finished."""
    for j in db.q("SELECT id,kind,ref FROM jobs WHERE status='running' AND kind!='publish'"):
        if (pid is None or project_of(j["kind"], j["ref"]) == pid) and j["id"] in live:
            live[j["id"]]["stop"] = True


def _about(kind, ref) -> str:
    kind = "render" if kind.startswith("lead_") else kind
    sql = {"script": "SELECT title t FROM videos WHERE id=?", "comic": "SELECT title t FROM videos WHERE id=?", "replot": "SELECT title t FROM videos WHERE id=?", "render": "SELECT title t FROM videos WHERE id=?", "publish": "SELECT title t FROM outputs WHERE id=?", "project_step": "SELECT title t FROM steps WHERE id=?",
           "film_model": "SELECT name t FROM files WHERE id=?", "folder_scan": "SELECT path t FROM folders WHERE id=?", "folder_look": "SELECT path t FROM folders WHERE id=?"}.get(kind)
    r = db.one(sql, ref) if sql else None
    return (r["t"] or "") if r else ""


def _video(kind, ref) -> int | None:
    if kind == "publish":
        r = db.one("SELECT video_id v FROM outputs WHERE id=?", ref)
        return r["v"] if r else None
    return ref if kind in ("script", "replot", "comic", "render", "lead_comic", "lead_post") else None


KEEP = 5  # số video làm sẵn chờ đăng của mỗi dự án, đủ rồi thì nghỉ
AGAIN, TRIES = 6 * 3600, 3  # việc hỏng tự làm lại sau 6 giờ, tối đa 3 lần
KEPT = ("script", "comic", "render", "publish")  # việc gắn với một video
PLANNED = ("project_strategy", "project_plan", "strategy", "ideas", "stats", "report", "cleanup", "folder_scan", "folder_look")  # engine tự xếp lại khi còn cần


def spent(v) -> bool:
    """A broken video the app won't try again by itself: it was tried enough, or a post may be half done and a retry could post it twice."""
    return v["tries"] >= TRIES or _posting(v["id"])


def _posting(vid) -> bool:
    return bool(db.one("""SELECT 1 FROM outputs o WHERE o.video_id=? AND (o.youtube_id IS NOT NULL OR o.upload_url IS NOT NULL
        OR EXISTS(SELECT 1 FROM jobs WHERE kind='publish' AND ref=o.id AND status='failed'))""", vid))


def _last(vid) -> float:
    return db.one("SELECT COALESCE(MAX(updated),0) t FROM jobs WHERE kind IN('script','comic','render') AND ref=?", vid)["t"]


def revive(now: float):
    """Try broken work again without asking. A video that keeps failing its checks is dropped, never posted."""
    from . import engine
    for v in db.q("SELECT id,title,status,script,tries FROM videos WHERE status IN('failed','held') AND demo=0"):
        if _last(v["id"]) > now - AGAIN:
            continue
        if spent(v):
            if v["status"] == "held" and not _posting(v["id"]):
                db.update("videos", v["id"], status="cancelled")
                db.log(f"Bỏ video '{v['title']}': làm lại {TRIES} lần vẫn chưa đạt", "warn")
            continue
        made = db.one("SELECT 1 FROM outputs WHERE video_id=?", v["id"])
        status = "scripted" if v["script"] and (made or v["status"] == "failed") else "planned"  # bị giữ lại vì kịch bản chưa đạt thì viết mới
        db.run("DELETE FROM jobs WHERE status='failed' AND kind IN('script','comic','render') AND ref=?", v["id"])
        db.update("videos", v["id"], status=status, error="", tries=v["tries"] + 1)
        engine.film(v["id"]) if status == "scripted" else db.enqueue("script", v["id"])
        db.log(f"Tự làm lại video '{v['title']}', lần {v['tries'] + 1}")
    for s in db.q("SELECT s.id,s.title,s.tries FROM steps s JOIN phases f ON f.id=s.phase_id WHERE s.kind='ai' AND s.status='failed' AND s.tries<? AND (f.status IN('running','done') OR s.rush>0)", TRIES):
        j = db.one("SELECT MAX(updated) t FROM jobs WHERE kind='project_step' AND ref=?", s["id"])
        if (j["t"] or 0) > now - AGAIN:
            continue
        db.run("DELETE FROM jobs WHERE status='failed' AND kind='project_step' AND ref=?", s["id"])
        db.update("steps", s["id"], status="running", result="", tries=s["tries"] + 1)
        db.enqueue("project_step", s["id"])
        db.log(f"Tự làm lại bước '{s['title']}', lần {s['tries'] + 1}")


def _again(j) -> float | None:
    """When a failed job is tried again by itself. None: never."""
    if j["kind"] == "project_step":
        s = db.one("SELECT tries FROM steps WHERE id=?", j["ref"])
        return j["updated"] + AGAIN if s and s["tries"] < TRIES else None
    return j["updated"] + AGAIN if j["kind"] in PLANNED else None


def hold(p) -> dict | None:
    """Why an active project stands still, and when it goes on by itself."""
    from . import acting, ai, comic, config, crew, local
    if config.get("ai_provider") in ("none", "mcp", "demo"):
        return None
    full = ai.blocked()
    if acting.style(p) == "story_wait":
        if not acting.can_act():
            return {"text": "Phim 3D cần Blender trên máy này", "at": None}
        n = db.one("SELECT COUNT(*) n, SUM(state='done') d FROM files WHERE project_id=? AND kind='model' AND state NOT IN('skip','error')", p["id"])
        if not n["n"]:
            return {"text": "Chưa có mô hình 3D nào để làm nhân vật, hãy nối thư mục game ở mục Tư liệu", "at": None}
        if local.room(p["id"]) and not full:
            return {"text": f"Đang tìm nhân vật cho phim, đã xem {n['d'] or 0}/{n['n']} mô hình", "at": None}
        return {"text": f"Chờ AI nhận ra nhân vật, đã xem {n['d'] or 0}/{n['n']} mô hình. " + (full[0] if full else "Đã dùng hết phần hạn mức API key dành cho việc đọc hôm nay"), "at": full[1] if full else ai.tomorrow()}
    if full:
        return {"text": full[0], "at": full[1]}
    see = [v for v in db.q("SELECT title,status,comic,demo FROM videos WHERE project_id=? AND status='scripted' ORDER BY publish_at", p["id"]) if comic.waits(v)]
    if see:
        return {"text": f"Truyện tranh của '{see[0]['title']}'{f' và {len(see) - 1} video khác' if len(see) > 1 else ''} đã xong, chờ bạn xem rồi mới dựng video", "at": None}
    made = db.q("SELECT id,title,publish_at,approved,status,demo FROM videos WHERE project_id=? AND status='ready' AND demo=0 ORDER BY publish_at", p["id"])
    if made and not db.one("SELECT 1 FROM videos WHERE project_id=? AND status='planned' AND demo=0 AND rush>0", p["id"]):
        v, left = made[0], db.one("SELECT COUNT(*) n FROM videos WHERE project_id=? AND status='planned' AND demo=0", p["id"])["n"]
        if left and len(made) < KEEP:
            return None  # sẽ làm tiếp ngay ở lượt sau
        if all(crew.needs_ceo(x) for x in made):
            return {"text": f"Đã làm xong {len(made)} video, chờ bạn duyệt để đăng" + (f". Còn {left} video sẽ làm tiếp khi có video được đăng, hoặc bấm Làm ngay" if left else ""), "at": None}
        return {"text": f"Đã làm xong {len(made)} video, '{v['title']}' đăng trước" + (f". Còn {left} video sẽ làm tiếp sau đó, hoặc bấm Làm ngay" if left else ""), "at": v["publish_at"]}
    return None


def _ahead(j) -> str:
    """What a queued job that could start now is waiting for: the one before it in the same lane."""
    lane = " IN" if j["kind"] in ("comic", "render") else " NOT IN"
    r = db.one(f"SELECT kind,ref FROM jobs WHERE status='running' AND kind{lane}('comic','render') ORDER BY updated LIMIT 1")
    if not r:
        return ""
    p = db.one("SELECT name FROM projects WHERE id=?", project_of(r["kind"], r["ref"]))
    return f"Chờ làm xong: {WORK.get(r['kind'], r['kind']).lower()} {_about(r['kind'], r['ref'])}".strip() + (f" (dự án {p['name']})" if p else "")


def public() -> dict:
    """{"now": [...], "projects": {id: {"now", "next", "waiting", "stuck", "you"}}}; project 0 is the channel's own work."""
    from . import cast, comic, crew
    out = {p["id"]: {"now": [], "next": None, "waiting": 0, "stuck": [], "you": []} for p in db.q("SELECT id FROM projects WHERE status!='closed'")}
    out[0] = {"now": [], "next": None, "waiting": 0, "stuck": [], "you": []}
    rows = db.q("SELECT * FROM jobs WHERE status IN('running','queued') OR (status='failed' AND updated>?) ORDER BY status='running' DESC,run_at", time.time() - 3 * 86400)
    for j in rows:
        pid = project_of(j["kind"], j["ref"]) or 0
        if pid not in out:
            continue
        p, x = out[pid], {"job": j["id"], "project": pid, "work": WORK.get(j["kind"], j["kind"]), "about": _about(j["kind"], j["ref"]), "video": _video(j["kind"], j["ref"])}
        if j["status"] == "running":
            me = live.get(j["id"], {})
            p["now"].append({**x, "step": me.get("step", ""), "since": j["updated"], "stopping": me.get("stop", False), "can_stop": j["kind"] != "publish", "who": crew.who(j["kind"], me.get("step", ""))})
        elif j["status"] == "queued":
            p["waiting"] += 1
            if not p["next"]:
                if "Unity chưa có giấy phép" in j["error"]:
                    p["you"].append({"text": f"{j['error'][:250]} YouTool tự thử lại mỗi 10 phút", "video": x["video"]})
                p["next"] = {**x, "at": j["run_at"] if j["run_at"] > time.time() + 30 else None, "why": j["error"][:200] or (_ahead(j) if j["run_at"] <= time.time() + 30 else "")}
        elif j["kind"] in PLANNED and j["updated"] < time.time() - AGAIN - 600:
            continue  # quá giờ mà không được xếp lại nghĩa là không còn cần
        elif j["kind"] not in KEPT and not db.one("SELECT 1 FROM jobs WHERE kind=? AND ref IS ? AND id>?", j["kind"], j["ref"], j["id"]):  # video hỏng được tính ở dưới
            p["stuck"].append({**x, "why": j["error"][:200], "auto": _again(j)})
    if cast.state["do"] and cast.state["pid"] in out:
        out[cast.state["pid"]]["now"].append({"job": None, "project": cast.state["pid"], "work": CAST[cast.state["do"]], "about": "", "video": None, "step": "", "since": cast.state["at"], "stopping": False, "can_stop": False})
    for c in db.q("SELECT project_id,ts FROM chat WHERE state='working'"):
        if (pid := c["project_id"] or 0) in out:
            out[pid]["now"].append({"job": None, "project": pid, "work": "Trả lời bạn trong khung chat", "about": "", "video": None, "step": "", "since": c["ts"], "stopping": False, "can_stop": False})
    for v in db.q("SELECT id,title,status,error,project_id,tries FROM videos WHERE status IN('failed','held')"):
        if (pid := v["project_id"] or 0) in out:
            out[pid]["stuck"].append({"job": None, "project": pid, "work": "Video bị lỗi" if v["status"] == "failed" else "Video đang giữ lại", "about": v["title"], "video": v["id"], "why": (v["error"] or "")[:200], "auto": None if spent(v) else _last(v["id"]) + AGAIN})
    for v in db.q("SELECT id,title,project_id,status,comic,demo FROM videos WHERE status='scripted'"):
        if comic.waits(v) and (pid := v["project_id"] or 0) in out:
            out[pid]["you"].append({"text": f"Xem truyện tranh: {v['title']}", "video": v["id"]})
    for v in db.q("SELECT id,title,project_id,status,approved,demo FROM videos WHERE status='ready' AND approved!=1 AND demo=0"):
        if crew.needs_ceo(v) and (pid := v["project_id"] or 0) in out:
            out[pid]["you"].append({"text": f"Duyệt video: {v['title']}", "video": v["id"]})
    for a in db.q("SELECT project_id,matter,title FROM approvals WHERE status='wait' AND payload IS NOT NULL"):
        if (pid := a["project_id"] or 0) in out:
            out[pid]["you"].append({"text": f"Duyệt {crew.MATTERS[a['matter']][0].lower()}: {a['title']}", "video": None, "go": "doi"})
    for p in db.q("SELECT * FROM projects WHERE status='active'"):
        out[p["id"]]["hold"] = None if out[p["id"]]["now"] else hold(p)
    return {"now": [x for p in out.values() for x in p["now"]], "projects": out}


def retry(jid: int):
    if not db.run("UPDATE jobs SET status='queued', attempts=0, run_at=?, error='' WHERE id=? AND status='failed' AND kind NOT IN('script','comic','render','publish')", time.time(), jid):
        raise ValueError("Việc này không còn để chạy lại")
    db.run("UPDATE steps SET status='running', result='', tries=0 WHERE status='failed' AND id=(SELECT ref FROM jobs WHERE id=? AND kind='project_step')", jid)


def drop(jid: int):
    db.run("DELETE FROM jobs WHERE id=? AND status='failed'", jid)
