"""What the AI is doing right now, project by project, what waits and what needs the owner. Also how a running job is asked to stop."""
import threading
import time

from . import db

_me = threading.local()
live: dict[int, dict] = {}  # số việc -> bước đang làm và đã được yêu cầu dừng chưa

WORK = {"script": "Viết kịch bản", "render": "Dựng video", "publish": "Đăng video", "project_strategy": "Lập chiến lược", "project_plan": "Lập kế hoạch", "project_step": "Nghiên cứu", "folder_scan": "Tìm file mới trong thư mục",
        "folder_look": "Đọc thư mục", "strategy": "Lập chiến lược kênh", "ideas": "Tìm ý tưởng video", "stats": "Lấy số liệu", "report": "Viết báo cáo", "cleanup": "Dọn dẹp", "channel_info": "Cập nhật mô tả kênh"}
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
    sql = {"script": "SELECT project_id p FROM videos WHERE id=?", "render": "SELECT project_id p FROM videos WHERE id=?", "publish": "SELECT v.project_id p FROM outputs o JOIN videos v ON v.id=o.video_id WHERE o.id=?",
           "project_step": "SELECT project_id p FROM steps WHERE id=?", "folder_scan": "SELECT project_id p FROM folders WHERE id=?", "folder_look": "SELECT project_id p FROM folders WHERE id=?",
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
    sql = {"script": "SELECT title t FROM videos WHERE id=?", "render": "SELECT title t FROM videos WHERE id=?", "publish": "SELECT title t FROM outputs WHERE id=?", "project_step": "SELECT title t FROM steps WHERE id=?",
           "folder_scan": "SELECT path t FROM folders WHERE id=?", "folder_look": "SELECT path t FROM folders WHERE id=?"}.get(kind)
    r = db.one(sql, ref) if sql else None
    return (r["t"] or "") if r else ""


def _video(kind, ref) -> int | None:
    if kind == "publish":
        r = db.one("SELECT video_id v FROM outputs WHERE id=?", ref)
        return r["v"] if r else None
    return ref if kind in ("script", "render") else None


def public() -> dict:
    """{"now": [...], "projects": {id: {"now", "next", "waiting", "stuck", "you"}}}; project 0 is the channel's own work."""
    from . import cast, config, phases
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
            p["now"].append({**x, "step": me.get("step", ""), "since": j["updated"], "stopping": me.get("stop", False), "can_stop": j["kind"] != "publish"})
        elif j["status"] == "queued":
            p["waiting"] += 1
            if not p["next"]:
                p["next"] = {**x, "at": j["run_at"] if j["run_at"] > time.time() + 30 else None, "why": j["error"][:200]}
        elif j["kind"] not in ("script", "render", "publish") and not db.one("SELECT 1 FROM jobs WHERE kind=? AND ref IS ? AND id>?", j["kind"], j["ref"], j["id"]):  # video hỏng được tính ở dưới
            p["stuck"].append({**x, "why": j["error"][:200]})
    if cast.state["do"] and cast.state["pid"] in out:
        out[cast.state["pid"]]["now"].append({"job": None, "project": cast.state["pid"], "work": CAST[cast.state["do"]], "about": "", "video": None, "step": "", "since": cast.state["at"], "stopping": False, "can_stop": False})
    for c in db.q("SELECT project_id,ts FROM chat WHERE state='working'"):
        if (pid := c["project_id"] or 0) in out:
            out[pid]["now"].append({"job": None, "project": pid, "work": "Trả lời bạn trong khung chat", "about": "", "video": None, "step": "", "since": c["ts"], "stopping": False, "can_stop": False})
    for v in db.q("SELECT id,title,status,error,project_id FROM videos WHERE status IN('failed','held')"):
        if (pid := v["project_id"] or 0) in out:
            out[pid]["stuck"].append({"job": None, "project": pid, "work": "Video bị lỗi" if v["status"] == "failed" else "Video đang giữ lại", "about": v["title"], "video": v["id"], "why": (v["error"] or "")[:200]})
    if config.get("require_approval"):
        for v in db.q("SELECT id,title,project_id FROM videos WHERE status='ready' AND approved=0 AND demo=0"):
            if (pid := v["project_id"] or 0) in out:
                out[pid]["you"].append({"text": f"Duyệt video: {v['title']}", "video": v["id"]})
    for pid, p in out.items():
        if pid:
            p["you"] += [{"text": x, "video": None} for x in phases.waiting(pid)]
    return {"now": [x for p in out.values() for x in p["now"]], "projects": out}


def retry(jid: int):
    if not db.run("UPDATE jobs SET status='queued', attempts=0, run_at=?, error='' WHERE id=? AND status='failed' AND kind NOT IN('script','render','publish')", time.time(), jid):
        raise ValueError("Việc này không còn để chạy lại")


def drop(jid: int):
    db.run("DELETE FROM jobs WHERE id=? AND status='failed'", jid)
