"""A project's plan: small phases, each with steps that the app really carries out, and the knowledge the AI works from."""
import json
import threading
import time

from . import acting, activity, ai, comic, config, crew, db, engine
from .schemas import Knowledge, Plan

LOCK = threading.RLock()
MAX_PHASES, MAX_STEPS, NOTE = 8, 15, 20000
OPEN = "('todo','running')"

ASK = ("Lập kế hoạch cho dự án, chia thành các phase nhỏ nối tiếp nhau. Mỗi phase dài khoảng 1-2 tuần, có một mốc rõ ràng và 2-8 bước. Hai loại bước:\n"
       "- ai: việc nghiên cứu hoặc phân tích mà bạn làm được bằng chữ (tìm hiểu người chơi, đối thủ, từ khóa, rút kinh nghiệm từ số liệu). Kết quả được lưu vào kiến thức dự án để các video sau dùng.\n"
       "- video: một video sẽ được viết, dựng và đăng tự động. title là tiêu đề, detail là góc nhìn, format là long hoặc short.\n"
       "Kế hoạch phải tự chạy từ đầu đến cuối mà không cần chủ kênh làm, chọn, duyệt hay cung cấp thêm gì. Chỗ cần quyết định thì bạn quyết định; thiếu tư liệu hay thông tin thì chọn cách làm được với thứ đang có trong dự án. "
       "Không đưa vào việc YouTool không làm được như quay phim ngoài đời, chạy quảng cáo, đăng mạng xã hội khác, nhắn tin cho người khác. "
       "Số video khớp với so_video_moi_tuan. Không lặp lại video hay bước đã có. ")


# ---- kiến thức ---------------------------------------------------------------
def notes(pid) -> list[dict]:
    return db.q("SELECT id,title,text,source,updated FROM notes WHERE project_id=? ORDER BY id", pid)


def knowledge(pid, total=45000) -> list[dict]:
    """What goes into a prompt: the owner's notes first, then their documents, then the newest of the AI's."""
    out = []
    for n in db.q("SELECT * FROM notes WHERE project_id=? ORDER BY CASE source WHEN 'user' THEN 0 WHEN 'file' THEN 1 ELSE 2 END, CASE source WHEN 'ai' THEN -updated ELSE id END", pid):
        t = n["text"][:max(0, min(8000, total))]
        total -= len(t)
        out.append({"so": n["id"], "ten": n["title"], "tu": {"ai": "AI nghiên cứu", "file": "tài liệu nội bộ"}.get(n["source"], "chủ kênh"), "noi_dung": t + ("… (đã cắt bớt)" if len(t) < len(n["text"]) else "")})
    return out


def save_note(pid, title: str, text: str, nid=None, source="user") -> int:
    title, text = " ".join(title.split())[:150], text.strip()
    if not title or not text:
        raise ValueError("Ghi chú cần có tên và nội dung")
    if len(text) > NOTE:
        raise ValueError(f"Mỗi ghi chú tối đa {NOTE} ký tự. Hãy chia thành nhiều ghi chú")
    if nid:
        if not db.run("UPDATE notes SET title=?,text=?,source=?,updated=? WHERE id=? AND project_id=?", title, text, source, time.time(), nid, pid):
            raise ValueError("Không có ghi chú này")
        return nid
    if db.one("SELECT COUNT(*) n FROM notes WHERE project_id=?", pid)["n"] >= 100:
        raise ValueError("Dự án đã có 100 ghi chú, hãy xóa bớt")
    return db.insert("notes", project_id=pid, title=title, text=text, source=source, updated=time.time())


def drop_note(pid, nid):
    if not db.run("DELETE FROM notes WHERE id=? AND project_id=?", nid, pid):
        raise ValueError("Không có ghi chú này")


# ---- kế hoạch ----------------------------------------------------------------
def has_open(pid) -> bool:
    return bool(db.one(f"SELECT 1 FROM phases WHERE project_id=? AND status IN {OPEN}", pid))


def phase(pid, fid) -> dict:
    f = db.one("SELECT * FROM phases WHERE id=? AND project_id=? AND status!='dropped'", fid, pid)
    if not f:
        raise ValueError("Dự án không có phase này")
    return f


def step(pid, sid) -> dict:
    s = db.one("SELECT * FROM steps WHERE id=? AND project_id=?", sid, pid)
    if not s:
        raise ValueError("Dự án không có bước này")
    return s


def add_phase(pid, name: str, goal: str = "") -> int:
    with LOCK:
        if not name.strip():
            raise ValueError("Thiếu tên phase")
        if db.one(f"SELECT COUNT(*) n FROM phases WHERE project_id=? AND status IN {OPEN}", pid)["n"] >= MAX_PHASES:
            raise ValueError(f"Mỗi kế hoạch tối đa {MAX_PHASES} phase chưa xong")
        n = db.one("SELECT COALESCE(MAX(position),0) n FROM phases WHERE project_id=?", pid)["n"]
        return db.insert("phases", project_id=pid, name=name.strip()[:120], goal=goal.strip()[:500], position=n + 1)


def add_step(pid, fid, kind: str, title: str, detail: str = "", fmt: str = "") -> int:
    with LOCK:
        f = phase(pid, fid)
        if f["status"] not in ("todo", "running"):
            raise ValueError("Phase này đã xong, hãy thêm vào phase khác")
        if kind not in ("video", "ai") or not title.strip():
            raise ValueError("Bước cần có tên, và loại là video hoặc ai")
        n = db.one("SELECT COUNT(*) n, COALESCE(MAX(position),0) p FROM steps WHERE phase_id=? AND status!='dropped'", fid)
        if n["n"] >= MAX_STEPS:
            raise ValueError(f"Mỗi phase tối đa {MAX_STEPS} bước")
        return db.insert("steps", project_id=pid, phase_id=fid, kind=kind, title=title.strip()[:200], detail=detail.strip()[:2000],
                         format=(fmt or "long") if kind == "video" else "", position=n["p"] + 1)


def replace(pid, plan: Plan) -> int:
    """Put a new plan in place of whatever has not been done yet."""
    todo = [f for f in plan.phases[:MAX_PHASES] if f.name.strip() and any(s.title.strip() for s in f.steps)]
    if not todo:
        raise ValueError("Kế hoạch chưa có bước nào")
    with LOCK:
        drop_open(pid)
        for f in todo:
            fid = add_phase(pid, f.name, f.goal)
            for s in f.steps[:MAX_STEPS]:
                if s.title.strip():
                    add_step(pid, fid, s.kind, s.title, s.detail, s.format)
    db.log(f"Đã lập kế hoạch {len(todo)} phase{engine.at(engine.desk(pid=pid))}")
    return len(todo)


def drop_open(pid):
    with LOCK:
        for f in db.q(f"SELECT id FROM phases WHERE project_id=? AND status IN {OPEN}", pid):
            drop_phase(pid, f["id"])


def drop_phase(pid, fid):
    """Stop a phase. Finished steps stay in the history, and videos already written go on to be posted."""
    with LOCK:
        if phase(pid, fid)["status"] == "done":
            raise ValueError("Phase này đã xong")
        for s in db.q("SELECT * FROM steps WHERE phase_id=? AND status NOT IN('done','dropped')", fid):
            v = s["video_id"] and db.one("SELECT status FROM videos WHERE id=?", s["video_id"])
            if v and v["status"] not in ("planned", "needs_script", "cancelled"):
                db.update("steps", s["id"], status="done")
            else:
                drop_step(pid, s["id"])
        kept = db.one("SELECT 1 FROM steps WHERE phase_id=? AND status='done'", fid)
        db.update("phases", fid, status="done" if kept else "dropped", finished=time.time())


def drop_step(pid, sid):
    with LOCK:
        s = step(pid, sid)
        if s["status"] in ("done", "dropped"):
            raise ValueError("Bước này đã xong")
        v = s["video_id"] and db.one("SELECT status FROM videos WHERE id=?", s["video_id"])
        if v and v["status"] not in ("published", "cancelled"):
            if engine.busy(s["video_id"]):
                raise ValueError("Video của bước này đang được dựng hoặc đang đăng. Hãy thử lại sau vài phút")
            engine.cancel_video(s["video_id"])
        db.run("DELETE FROM jobs WHERE kind='project_step' AND ref=? AND status IN('queued','failed')", sid)
        db.update("steps", sid, status="dropped")


def start_phase(pid, fid):
    with LOCK:
        if phase(pid, fid)["status"] != "todo":
            raise ValueError("Phase này đã bắt đầu")
        db.update("phases", fid, status="running", started=time.time())


def finish_step(pid, sid, result: str = ""):
    """An outside AI hands in a step it did."""
    s = step(pid, sid)
    if s["kind"] == "video":
        raise ValueError("Bước video tự xong khi video được đăng")
    if s["status"] not in ("todo", "running", "failed"):
        raise ValueError("Bước này đã xong")
    if result.strip():
        save_note(pid, s["title"], result[:NOTE], source="ai")
    db.run("DELETE FROM jobs WHERE kind='project_step' AND ref=? AND status IN('queued','failed')", sid)
    db.update("steps", sid, status="done", result=result.strip()[:300])


def retry_step(pid, sid):
    s = step(pid, sid)
    if s["kind"] != "ai" or s["status"] != "failed":
        raise ValueError("Bước này không cần thử lại")
    db.run("DELETE FROM jobs WHERE kind='project_step' AND ref=? AND status='failed'", sid)
    db.update("steps", sid, status="running", result="", tries=0)
    db.enqueue("project_step", sid)


def rush_step(pid, sid) -> str:
    """The owner wants this step now: it goes ahead of its phase and of all other work. A video keeps its publishing time."""
    with LOCK:
        s = step(pid, sid)
        if s["status"] in ("done", "dropped"):
            raise ValueError("Bước này đã xong")
        db.update("steps", sid, rush=time.time())
        if s["kind"] == "video":
            if not s["video_id"]:
                s["video_id"] = engine.add_video(s["title"], s["detail"], s["format"], False, engine.desk(pid=pid))
                db.update("steps", sid, status="running", video_id=s["video_id"])
            return engine.rush_video(s["video_id"])
        if config.get("ai_provider") in ("none", "mcp", "demo"):
            raise ValueError("Hãy chọn một bộ não AI ở trang Cài đặt trước")
        db.run("DELETE FROM jobs WHERE kind='project_step' AND ref=? AND status='failed'", sid)
        db.update("steps", sid, status="running", result="", tries=0)
        db.hurry("project_step", sid)
    return f"Bước '{s['title']}' {engine.soon(engine.desk(pid=pid))}"


def context(d) -> dict:
    pid = engine.pkey(d)
    c = engine.campaign(d)
    return {**engine.context(d), "chien_luoc": c and c["strategy"], "ke_hoach": outline(pid), "ket_qua": engine.performance(d)}


def outline(pid, most=300) -> list[dict]:
    """The plan as the AI sees it. most: characters kept of each step's detail."""
    return [{"phase": f["id"], "ten": f["name"], "moc": f["goal"], "tinh_trang": f["status"],
             "cac_buoc": [{"buoc": s["id"], "loai": s["kind"], "ten": s["title"], "chi_tiet": s["detail"][:most], "tinh_trang": s["status"], "video": s["video_id"], "dang_o": s["now"]} for s in f["steps"]]}
            for f in public(pid)]


def make(d, want: str = "", ordered=True) -> int:
    """Ask the brain for a plan and put it in place. ordered: the owner asked for it; otherwise it first goes to whoever signs plans, and 0 means it waits."""
    draft = lambda more="": ai.ask(Plan, engine.rules(d.project), ASK + engine.ABOUT + acting.style_note(d.project) + engine.LEARN + (f"\nYêu cầu của chủ kênh, phải theo: {want}\n" if want.strip() else "")
                  + "Kế hoạch mới thay cho các phase chưa xong; phase đã xong giữ nguyên, không lặp lại.\n"
                  + engine.data({**context(d), "video_da_co": [v["title"] for v in db.q(f"SELECT title FROM videos WHERE {engine.mine(d)} AND status!='cancelled' ORDER BY id DESC LIMIT 100")]}) + crew.returned("plan", d) + more, "kế hoạch dự án")
    plan = draft()
    if not ordered:
        plan = crew.clear("plan", d, lambda x: f"{len(x.phases)} phase: " + "; ".join(f.name for f in x.phases), plan, draft, lambda x: x.model_dump())
        if not plan:
            return 0
    if db.one("SELECT status FROM projects WHERE id=?", engine.pkey(d))["status"] == "closed":
        return 0
    return replace(engine.pkey(d), plan)


def run_step(sid):
    """Research or analysis the AI does by itself; the outcome becomes knowledge."""
    s = db.one("SELECT * FROM steps WHERE id=?", sid)
    if not s or s["status"] != "running" or s["kind"] != "ai":
        return
    d = engine.desk(pid=s["project_id"])
    p = d.project
    found = ai.research(f"{s['title']} ({s['detail']}). Sản phẩm: {p['name']}, trang chính thức: {p['links'] or 'chưa có'}")
    k = ai.ask(Knowledge, engine.RULES, f"Làm bước sau của kế hoạch dự án và viết kết quả để các video sau dùng: {s['title']}. {s['detail']}\n"
               "Viết cụ thể, dưới 700 từ. Dữ kiện phải có trong dữ liệu dưới đây, kèm URL nếu có; điều gì là nhận định của bạn thì ghi rõ là nhận định. "
               "Không hỏi lại và không giao việc cho chủ kênh. Bước cần chọn hay duyệt thì bạn tự chọn, ghi rõ đã chọn gì và vì sao. Thiếu dữ liệu, hoặc bước cần việc chỉ người làm được, thì chọn cách làm tốt nhất với thứ đang có. "
               "Tư liệu: chỉ dùng thứ thuộc dự án của chủ kênh; thứ nào có dấu hiệu của bên khác hoặc không rõ nguồn gốc thì bỏ ra và chọn thứ thay. Không tự nhận là đã có giấy phép hay xác nhận của ai.\n" + engine.ABOUT + engine.data({**context(d), "nghien_cuu": found}), "bước dự án")
    with LOCK:
        if db.one("SELECT status FROM steps WHERE id=?", sid)["status"] != "running":  # chủ kênh đã bỏ bước này trong lúc AI làm
            return
        save_note(s["project_id"], s["title"], k.text[:NOTE], source="ai")
        db.update("steps", sid, status="done", result=k.summary[:300])
    db.log(f"Xong bước '{s['title']}'{engine.at(d)}")


# ---- chạy kế hoạch -------------------------------------------------------------
def sync(pid):
    """Video steps follow their video."""
    db.run("""UPDATE steps SET status='done' WHERE project_id=? AND status='running' AND video_id IN(SELECT id FROM videos WHERE status IN('published','demo_done'))""", pid)
    db.run("""UPDATE steps SET status='dropped' WHERE project_id=? AND status='running' AND video_id IN(SELECT id FROM videos WHERE status='cancelled')""", pid)


def advance(d, provider):
    """Move a project's plan one notch: start the next phase, and the steps whose turn has come. Safe to run at any time."""
    pid = engine.pkey(d)
    with LOCK:
        sync(pid)
        for _ in range(MAX_PHASES + 1):
            run = db.q("SELECT * FROM phases WHERE project_id=? AND status='running' ORDER BY position", pid)
            for f in run:
                _advance_phase(d, f, provider)
            if db.one("SELECT 1 FROM phases WHERE project_id=? AND status='running'", pid):
                return
            f = db.one("SELECT id,name FROM phases WHERE project_id=? AND status='todo' ORDER BY position LIMIT 1", pid)
            if not f:
                return
            db.update("phases", f["id"], status="running", started=time.time())
            db.log(f"Bắt đầu phase '{f['name']}'{engine.at(d)}")


def _advance_phase(d, f, provider):
    steps = db.q("SELECT * FROM steps WHERE phase_id=? AND status!='dropped' ORDER BY position", f["id"])
    for s in steps:
        if s["status"] in ("done", "failed"):
            continue
        if s["kind"] == "ai":
            db.update("steps", s["id"], status="running")
            if provider not in ("none", "mcp"):
                db.enqueue("project_step", s["id"])
            return  # các bước sau dùng kết quả của bước này
        if not s["video_id"]:
            vid = engine.add_video(s["title"], s["detail"], s["format"], provider == "demo", d)
            db.update("steps", s["id"], status="running", video_id=vid)
    stuck = {v["id"] for v in db.q("SELECT id,status,tries FROM videos WHERE project_id=? AND status IN('held','failed')", f["project_id"]) if activity.spent(v)}  # video hỏng hẳn không chặn phần còn lại
    if all(s["status"] in ("done", "failed") or s["video_id"] in stuck for s in steps):
        db.update("phases", f["id"], status="done", finished=time.time())
        db.log(f"Xong phase '{f['name']}'{engine.at(d)}")


# ---- cho trang quản lý ------------------------------------------------------------
NOW = {"planned": "Đã lên lịch", "needs_script": "Chờ AI viết kịch bản", "needs_translation": "Chờ bản dịch", "scripted": "Chờ dựng", "ready": "Sẵn sàng đăng", "published": "Đã đăng",
       "held": "Đang giữ lại", "failed": "Bị lỗi", "demo_done": "Video mẫu đã xong"}


def public(pid) -> list[dict]:
    live = {(j["kind"], j["ref"]) for j in db.q("SELECT kind,ref FROM jobs WHERE status='running'")}
    out = db.q("SELECT id,name,goal,status FROM phases WHERE project_id=? AND status!='dropped' ORDER BY position", pid)
    for f in out:
        f["steps"] = []
        for s in db.q("""SELECT s.id,s.kind,s.title,s.detail,s.format,s.status,s.video_id,s.result,s.tries,MAX(s.rush,COALESCE(v.rush,0)) rush,v.id vid,v.status vs,v.tries vn,v.title vt,v.publish_at at,v.approved,v.comic,v.demo,
                (SELECT published FROM outputs WHERE video_id=v.id AND kind='main') posted FROM steps s LEFT JOIN videos v ON v.id=s.video_id
                WHERE s.phase_id=? AND s.status!='dropped' ORDER BY s.position""", f["id"]):
            busy = ("project_step", s["id"]) in live or any((k, s["video_id"]) in live for k in ("script", "comic", "render")) and s["kind"] == "video"
            if s["kind"] == "video" and s["vs"]:
                s["now"] = "Đang viết kịch bản" if ("script", s["video_id"]) in live else "Đang vẽ truyện tranh" if ("comic", s["video_id"]) in live else "Đang dựng" if ("render", s["video_id"]) in live else NOW.get(s["vs"], s["vs"])
                if s["vs"] == "ready" and crew.needs_ceo({"id": s["video_id"], "status": s["vs"], "approved": s["approved"], "demo": s["demo"]}):
                    s["now"] = "Chờ bạn duyệt"
                see = comic.waits({"status": s["vs"], "comic": s["comic"], "demo": s["demo"]}) and not busy
                if see:
                    s["now"] = "Chờ bạn xem truyện tranh"
                s["title"] = s["vt"] or s["title"]
            else:
                s["now"] = "Đang làm" if busy else {"running": "Chờ tới lượt", "failed": "Bị lỗi, sẽ tự thử lại" if s["tries"] < activity.TRIES else "Không làm được, đã bỏ qua", "done": s["result"], "todo": ""}[s["status"]]
            s["busy"], see = busy, s["now"] == "Chờ bạn xem truyện tranh"
            s["can_rush"] = not see and s["status"] != "done" and not busy and not s["rush"] and (s["kind"] == "ai" or s["vs"] in (None, *engine.AHEAD))
            s["rush"] = bool(s["rush"]) and not see and s["status"] != "done" and (s["kind"] == "ai" or s["vs"] in engine.AHEAD)
            if s["rush"] and not busy and s["now"] in ("Chờ tới lượt", "Đã lên lịch", "Chờ dựng"):
                s["now"] = "Làm ngay, chờ bắt đầu"
            broken = s["vs"] in ("held", "failed")
            if broken and not activity.spent({"id": s["vid"], "status": s["vs"], "tries": s["vn"]}):
                s["now"], broken = "Bị lỗi, sẽ tự thử lại", False
            s["you"] = s["now"] == "Chờ bạn duyệt" or see or broken
            for k in ("vs", "vt", "approved", "vid", "vn", "tries", "comic", "demo"):
                del s[k]
            f["steps"].append(s)
    return out


def adopt():
    """Plans made before the AI ran everything left steps for the owner; hand those to the AI."""
    with LOCK:
        for f in db.q("SELECT DISTINCT f.id,f.status FROM steps s JOIN phases f ON f.id=s.phase_id WHERE s.kind='user' AND s.status NOT IN('done','dropped') AND f.status!='dropped'"):
            db.run("UPDATE steps SET kind='ai' WHERE phase_id=? AND kind='user' AND status NOT IN('done','dropped')", f["id"])
            if f["status"] == "done":
                db.update("phases", f["id"], status="running", finished=None)
