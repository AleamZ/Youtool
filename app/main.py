"""Web server: dashboard, JSON API, Google sign-in callback and the MCP endpoint, all on one port."""
import hashlib
import hmac
import os
import secrets
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import accounts, activity, ai, attach, cast, chat, comic, config, crew, db, engine, film, gen, hyper, local, mcp_server, media, phases, project, studio, tools, voice, youtube, version
from . import models as offers

STATIC = Path(__file__).with_name("static")
mcp_app = None


@asynccontextmanager
async def lifespan(_):
    global mcp_app
    mcp_app = mcp_server.asgi()
    config.bootstrap()
    tools.refresh_path()
    chat.recover()
    crew.seed()
    threads = engine.start() if os.environ.get("YOUTOOL_ENGINE", "1") == "1" else []
    async with mcp_server.mcp.session_manager.run():
        yield
    engine.stop.set()
    engine.wake.set()
    for t in threads:
        t.join(2)


web = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@web.exception_handler(ValueError)
@web.exception_handler(youtube.YTError)
@web.exception_handler(voice.VoiceError)
@web.exception_handler(ai.AIError)
@web.exception_handler(gen.GenError)
@web.exception_handler(ai.CapReached)
async def friendly(_, e):
    return JSONResponse({"detail": str(e)}, 400)


@web.exception_handler(httpx.HTTPError)
async def network(_, e):
    return JSONResponse({"detail": f"Không kết nối được dịch vụ bên ngoài ({type(e).__name__})"}, 502)


# ---- đăng nhập ------------------------------------------------------------
def _sign(exp: int) -> str:
    return f"{exp}." + hmac.new(config.get("session_key").encode(), str(exp).encode(), hashlib.sha256).hexdigest()


def signed_in(req: Request) -> bool:
    c = req.cookies.get("yt_session", "")
    exp = c.split(".")[0]
    return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(c, _sign(int(exp)))


def owner(req: Request):
    if not signed_in(req):
        raise HTTPException(401, "Cần đăng nhập")
    # Trang web khác không gửi được tiêu đề này, nên không thể bấm nút thay chủ kênh.
    if req.method != "GET" and req.headers.get("x-youtool") != "1":
        raise HTTPException(403, "Yêu cầu không hợp lệ")


OWNER = [Depends(owner)]
fails: list[float] = []


class Login(BaseModel):
    password: str


@web.post("/api/login")
def login(b: Login):
    now = time.time()
    fails[:] = [t for t in fails if t > now - 300]
    if len(fails) >= 10:
        raise HTTPException(429, "Sai quá nhiều lần, hãy đợi 5 phút")
    if not config.check_password(b.password):
        fails.append(now)
        raise HTTPException(401, "Sai mật khẩu")
    r = JSONResponse({"ok": True})
    r.set_cookie("yt_session", _sign(int(now) + 30 * 86400), max_age=30 * 86400, httponly=True, samesite="lax",
                 secure=os.environ.get("YOUTOOL_PUBLIC_URL", "").startswith("https://"))
    return r


class Password(BaseModel):
    old: str
    new: str


@web.post("/api/password", dependencies=OWNER)
def password(b: Password):
    if not config.check_password(b.old):
        raise HTTPException(400, "Mật khẩu cũ không đúng")
    config.set_password(b.new)
    return {"ok": True}


# ---- dữ liệu --------------------------------------------------------------
@web.get("/api/state", dependencies=OWNER)
def state(channel: int = 0):
    ch = engine.desk(channel) or None  # trang quản lý xem từng kênh một
    k = engine.key(ch)
    vids = db.q("SELECT id,title,angle,format,status,error,publish_at,demo,approved,project_id,rush,comic FROM videos WHERE status!='cancelled' AND channel_id IS ? ORDER BY COALESCE(publish_at,created) DESC LIMIT 100", k)
    outs = db.q("""SELECT o.id,o.video_id,o.language,o.kind,o.status,o.title,o.upload_url LIKE 'studio:%' draft,o.youtube_id,o.published,o.privacy,o.duration,o.audio_path IS NOT NULL audio,o.video_path IS NOT NULL video,
        o.srt_path IS NOT NULL srt, o.thumb_path IS NOT NULL thumb,(SELECT views FROM stats WHERE scope='video' AND ref=o.youtube_id ORDER BY day DESC LIMIT 1) views FROM outputs o ORDER BY o.kind='dub',o.kind='channel',o.id""")
    for v in vids:
        v["outputs"] = [o for o in outs if o["video_id"] == v["id"]]
        v["see"], v["ask"] = comic.waits(v), crew.needs_ceo(v)
    goals = engine.goals(ch)
    return {"paused": config.get("paused"), "setup": tools.setup(bool(goals) or bool(db.one("SELECT 1 FROM goals g JOIN projects p ON p.id=g.project_id WHERE g.status='active' AND p.status='active'"))), "results": engine.performance(engine.everything(ch), 30), "projects": project.public(), "todo": engine.todos(), "activity": activity.public(), "crew": crew.public(k), "channel": k, "goals": goals, "campaign": engine.campaign(ch), "videos": vids,
            "chrome": studio.status, "found": [{k: f[k] for k in ("yt_id", "title", "label")} | {"handle": f.get("handle", ""), "avatar": studio.avatar_file(f["yt_id"]).exists()} for f in studio.found()], "channels": [{**c, "avatar": studio.avatar_file(c["yt_id"]).exists()} for c in db.q("SELECT id,title,yt_id,handle,language,follows,status,token LIKE 'chrome:%' chrome FROM channels ORDER BY is_main DESC,id")],
            "stats": db.q(f"SELECT day,SUM(views) views,SUM(subscribers) subscribers,SUM(watch_hours) watch_hours,{engine.CTR} ctr FROM stats WHERE scope='channel' AND ref IN({engine.GROUP}) GROUP BY day ORDER BY day", k, k),
            "jobs": db.q("SELECT id,kind,ref,status,run_at,error FROM jobs WHERE status!='done' ORDER BY status='running' DESC,run_at LIMIT 30"),
            "events": db.q("SELECT ts,level,text FROM events ORDER BY id DESC LIMIT 80"), "reports": db.q("SELECT day,body FROM reports WHERE channel_id=? ORDER BY day DESC LIMIT 30", k or 0),
            "version": version.state, "hyper3d": bool(accounts.rows(hyper.SERVICE)), "plan": ai.on_plan(), "paid": ai.paid(), "usage": {p: ai.used(p) for p in ("ai", "voice", "clip", "image", "model3d")}, "settings": {**config.public(), **{x: engine.cfg(ch, x) for x in config.CHANNEL_KEYS}}, "langs": config.LANGS, "redirect_uri": youtube.redirect_uri(),
            "timezone": config.get("timezone")}


@web.get("/api/video/{vid}", dependencies=OWNER)
def video(vid: int):
    v = mcp_server.get_video(vid)
    v["main"] = engine.main_lang(engine.channel(v["channel_id"]))
    v["gio_dang"] = v["publish_at"] and datetime.fromtimestamp(v["publish_at"], config.tz()).strftime("%Y-%m-%dT%H:%M")
    v["editable"] = v["status"] in engine.EDITABLE and not any(o["youtube_id"] for o in v["outputs"])
    v["see"], v["panels"] = comic.waits(v), comic.panels(vid, v["script"]["main"], v["format"], v["main"]) if v["script"] else []
    v["lead"] = db.q("SELECT matter,status,note FROM approvals WHERE ref=? AND by_='lead' AND note!='' AND id IN(SELECT MAX(id) FROM approvals WHERE ref=? AND by_='lead' GROUP BY matter) ORDER BY id", vid, vid)
    v["drawing"] = bool(db.one("SELECT 1 FROM jobs WHERE kind='comic' AND ref=? AND status IN('queued','running')", vid))
    v["files"] = {o["language"]: {"id": o["id"], "video": bool(o["video_path"] and Path(o["video_path"]).exists()), "kind": o["kind"],
                                  "thumbs": [n for n in range(1, media.THUMBS + 1) if engine.thumb_file(vid, o["language"], n).exists()]}
                  for o in db.q("SELECT * FROM outputs WHERE video_id=?", vid)}
    return v


@web.get("/api/video/{vid}/comic/{name}", dependencies=OWNER)
def comic_panel(vid: int, name: str):
    f = comic.file(vid, name)
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": "private, max-age=86400"})


class Edit(BaseModel):
    language: str = ""
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    thumbnail_text: str | None = None
    thumb: int | None = None
    scenes: list[dict] | None = None
    publish_at: str | None = None


@web.put("/api/video/{vid}", dependencies=OWNER)
def video_edit(vid: int, b: Edit):
    again = engine.edit_video(vid, b.language, b.model_dump(exclude={"language", "publish_at"}))
    if b.publish_at:
        engine.set_time(vid, b.publish_at)
    engine.kick()
    return {"rendering": again}


@web.post("/api/settings", dependencies=OWNER)
def settings(b: dict, channel: int = 0, project: int = 0):
    ch = engine.must_desk(channel, project)
    clean = {k: config.validate(k, v) for k, v in b.items()}  # kiểm tra hết rồi mới lưu
    for k, v in clean.items():
        if k in config.CHANNEL_KEYS:
            engine.put_cfg(ch, k, v)
        else:
            config.put(k, v)
            crew.synced(k, v)
    if "paused" in clean:
        if clean["paused"]:
            activity.stop()
        db.log("Chủ kênh đã " + ("tạm dừng" if clean["paused"] else "bật") + " vận hành tự động")
    engine.kick()
    return {"ok": True}


class Goal(BaseModel):
    text: str
    metric: str = ""
    target: float | None = None
    deadline: str = ""


@web.post("/api/goals", dependencies=OWNER)
def goal(b: Goal, channel: int = 0, project: int = 0):
    gid = mcp_server.add_goal(b.text, b.metric, b.target, b.deadline, channel, project)
    engine.kick()
    return {"id": gid}


@web.delete("/api/goals/{gid}", dependencies=OWNER)
def goal_done(gid: int):
    db.update("goals", gid, status="closed")
    return {"ok": True}


class NewVideo(BaseModel):
    title: str
    angle: str = ""
    format: str = "long"
    project: int = 0


@web.post("/api/videos", dependencies=OWNER)
def new_video(b: NewVideo, channel: int = 0):
    return {"id": mcp_server.add_video(b.title, b.angle, b.format, channel, b.project)}


# ---- đội ngũ và duyệt việc ---------------------------------------------------
class Decision(BaseModel):
    ok: bool
    note: str = ""


@web.post("/api/approvals/{aid}", dependencies=OWNER)
def approval(aid: int, b: Decision):
    text = crew.decide(aid, b.ok, b.note)
    engine.kick()
    return {"text": text}


class Gate(BaseModel):
    who: str


@web.put("/api/gates/{matter}", dependencies=OWNER)
def gate_set(matter: str, b: Gate):
    crew.set_gate(matter, b.who)
    engine.kick()
    return {"ok": True}


@web.get("/api/crew/{role}", dependencies=OWNER)
def crew_member(role: str):
    return crew.member(role)


class Member(BaseModel):
    on: bool | None = None
    job: str | None = None
    model: str | None = None


@web.put("/api/crew/{role}", dependencies=OWNER)
def crew_save(role: str, b: Member):
    crew.save_role(role, **b.model_dump())
    return crew.member(role)


class Skill(BaseModel):
    name: str = ""
    about: str = ""
    text: str
    tasks: list[str] = []
    on: bool = True


@web.post("/api/crew/{role}/skills", dependencies=OWNER)
def skill_new(role: str, b: Skill):
    return {"id": crew.save_skill(role, b.name, b.text, b.about, b.tasks, b.on)}


@web.put("/api/crew/{role}/skills/{sid}", dependencies=OWNER)
def skill_save(role: str, sid: int, b: Skill):
    return {"id": crew.save_skill(role, b.name, b.text, b.about, b.tasks, b.on, sid)}


@web.delete("/api/crew/{role}/skills/{sid}", dependencies=OWNER)
def skill_drop(role: str, sid: int):
    crew.drop_skill(role, sid)
    return {"ok": True}


class Want(BaseModel):
    want: str


@web.post("/api/crew/{role}/draft", dependencies=OWNER)
def skill_draft(role: str, b: Want):
    return crew.draft_skill(role, b.want)


# ---- dự án ------------------------------------------------------------------
class Project(BaseModel):
    name: str
    brief: str = ""
    audience: str = ""
    links: str = ""
    channel: int = 0
    goal: str = ""
    per_week: int = 2
    style: str | None = None
    kids: bool | None = None


@web.post("/api/projects", dependencies=OWNER)
def project_new(b: Project):
    pid = project.create(b.name, b.brief, b.audience, b.links, b.channel, b.goal, b.per_week)
    engine.kick()
    return {"id": pid}


@web.put("/api/projects/{pid}", dependencies=OWNER)
def project_save(pid: int, b: Project):
    project.save(pid, b.name, b.brief, b.audience, b.links, b.channel, b.style, b.kids)
    engine.kick()
    return {"ok": True}


@web.post("/api/projects/{pid}/status/{status}", dependencies=OWNER)
def project_status(pid: int, status: str):
    project.set_status(pid, status)
    engine.kick()
    return {"ok": True}


@web.post("/api/jobs/{jid}/{act}", dependencies=OWNER)
def job_action(jid: int, act: str):
    do = {"retry": activity.retry, "drop": activity.drop}.get(act)
    if not do:
        raise HTTPException(404)
    do(jid)
    engine.kick()
    return {"ok": True}


@web.post("/api/projects/{pid}/files", dependencies=OWNER)
async def project_upload(pid: int, req: Request, name: str, logo: bool = False):
    """The file itself is the request body, so a long clip never sits in memory."""
    await run_in_threadpool(project.get, pid)
    cap = project.BIG["logo" if logo else project.kind_of(name)]
    return {"id": await _take_in(req, project.folder(pid), cap, lambda tmp: project.add_file(pid, tmp, name, logo))}


async def _take_in(req: Request, folder: Path, cap: int, then):
    """Write the request body to a temporary file, hand it to `then`, and leave nothing behind."""
    tmp, n = folder / f"tai-{secrets.token_hex(8)}", 0
    try:
        with open(tmp, "wb") as f:
            async for part in req.stream():
                n += len(part)
                if n > cap:
                    raise ValueError(f"File lớn quá {cap >> 20} MB")
                await run_in_threadpool(f.write, part)
        return await run_in_threadpool(then, tmp)
    finally:
        for x in tmp.parent.glob(tmp.name + "*"):
            x.unlink(missing_ok=True)


class Note(BaseModel):
    note: str


@web.put("/api/projects/{pid}/files/{aid}", dependencies=OWNER)
def project_note(pid: int, aid: int, b: Note):
    db.update("assets", project.asset(pid, aid)["id"], note=b.note.strip()[:500])
    return {"ok": True}


@web.delete("/api/projects/{pid}/files/{aid}", dependencies=OWNER)
def project_file_delete(pid: int, aid: int):
    project.remove(pid, aid)
    return {"ok": True}


@web.get("/api/projects/{pid}/files/{aid}", dependencies=OWNER)
def project_file(pid: int, aid: int, full: int = 0):
    f = db.DATA / project.asset(pid, aid)["file"] if full else project.preview(pid, aid)
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": "private, max-age=86400"})


class Known(BaseModel):
    title: str
    text: str


@web.post("/api/projects/{pid}/notes", dependencies=OWNER)
def note_new(pid: int, b: Known):
    return {"id": phases.save_note(project.get(pid)["id"], b.title, b.text)}


@web.put("/api/projects/{pid}/notes/{nid}", dependencies=OWNER)
def note_save(pid: int, nid: int, b: Known):
    return {"id": phases.save_note(pid, b.title, b.text, nid)}


@web.delete("/api/projects/{pid}/notes/{nid}", dependencies=OWNER)
def note_drop(pid: int, nid: int):
    phases.drop_note(pid, nid)
    return {"ok": True}


# ---- thư mục trên máy ------------------------------------------------------
@web.get("/api/dirs", dependencies=OWNER)
def dirs(path: str = ""):
    return local.browse(path)


class Folder(BaseModel):
    path: str


@web.post("/api/projects/{pid}/folders", dependencies=OWNER)
def folder_add(pid: int, b: Folder):
    fid = local.add(pid, b.path)
    engine.kick()
    return {"id": fid}


@web.post("/api/projects/{pid}/folders/{fid}/scan", dependencies=OWNER)
def folder_scan(pid: int, fid: int):
    local.rescan(pid, fid)
    engine.kick()
    return {"ok": True}


@web.delete("/api/projects/{pid}/folders/{fid}", dependencies=OWNER)
def folder_drop(pid: int, fid: int):
    local.unlink(pid, fid)
    return {"ok": True}


@web.get("/api/projects/{pid}/models", dependencies=OWNER)
def models(pid: int, q: str = "", page: int = 0):
    return local.models(pid, q, max(0, page))


@web.get("/api/projects/{pid}/models/{xid}", dependencies=OWNER)
def model_picture(pid: int, xid: int):
    f = local._shot(project.get(pid)["id"], xid)
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": "private, max-age=86400"})


class ModelName(BaseModel):
    name: str
    what: str


@web.put("/api/projects/{pid}/models/{xid}", dependencies=OWNER)
def model_rename(pid: int, xid: int, b: ModelName):
    local.rename(pid, xid, b.name, b.what)
    return {"ok": True}


# ---- nhân vật và quay thử ----------------------------------------------------
def _sent(f: Path, age=0):
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": f"private, max-age={age}" if age else "no-cache"})


@web.get("/api/projects/{pid}/cast", dependencies=OWNER)
def cast_list(pid: int):
    return cast.public(pid)


@web.post("/api/projects/{pid}/take", dependencies=OWNER)
def cast_take(pid: int, b: cast.Take):
    cast.shoot(pid, b)
    return {"ok": True}


@web.get("/api/projects/{pid}/take/{at}", dependencies=OWNER)
def cast_clip(pid: int, at: int):
    return _sent(cast.clip(pid, at), 86400)


@web.get("/api/projects/{pid}/sample/{name}", dependencies=OWNER)
def cast_sample(pid: int, name: str):
    return _sent(cast.sample(pid, name), 86400)


@web.get("/api/projects/{pid}/cast/{xid}/side/{i}", dependencies=OWNER)
def cast_side(pid: int, xid: int, i: int):
    return _sent(cast.side(pid, xid, i), 86400)


class Films(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=12)


@web.post("/api/projects/{pid}/film", dependencies=OWNER)
def cast_film(pid: int, b: Films):
    film.order(pid, b.ids)
    return {"ok": True}


@web.put("/api/projects/{pid}/cast/{xid}/shape", dependencies=OWNER)
def cast_shape(pid: int, xid: int, b: cast.Body):
    cast.shape(pid, xid, b)
    return {"ok": True}


@web.put("/api/projects/{pid}/cast/{xid}/voice", dependencies=OWNER)
def cast_voice(pid: int, xid: int, b: cast.Sound):
    cast.set_voice(pid, xid, b)
    return {"ok": True}


@web.post("/api/projects/{pid}/cast/{xid}/say", dependencies=OWNER)
def cast_say(pid: int, xid: int, b: cast.Sound):
    return {"file": cast.say(pid, xid, b)}


@web.post("/api/projects/{pid}/cast/{xid}/{act}", dependencies=OWNER)
def cast_do(pid: int, xid: int, act: str):
    do = {"add": lambda: cast.mark(pid, xid, True), "drop": lambda: cast.mark(pid, xid, False), "look": lambda: cast.look(pid, xid), "read": lambda: cast.read(pid, xid), "film_on": lambda: film.use(pid, xid, True), "film_off": lambda: film.use(pid, xid, False)}.get(act)
    if not do:
        raise HTTPException(404)
    do()
    return {"ok": True}


@web.post("/api/projects/{pid}/{what}/{id}/{act}", dependencies=OWNER)
def plan_action(pid: int, what: str, id: int, act: str):
    do = {("steps", "rush"): phases.rush_step, ("steps", "drop"): phases.drop_step, ("steps", "retry"): phases.retry_step,
          ("phases", "start"): phases.start_phase, ("phases", "drop"): phases.drop_phase}.get((what, act))
    if not do:
        raise HTTPException(404)
    told = do(pid, id)
    engine.kick()
    return {"ok": True, "text": told if act == "rush" else ""}


@web.post("/api/videos/{vid}/{action}", dependencies=OWNER)
def video_action(vid: int, action: str):
    told = ""
    if action == "approve":
        engine.resume_video(vid)
    elif action == "rush":
        told = engine.rush_video(vid)
    elif action == "comic":
        told = engine.draw_comic(vid)
    elif action == "film":
        told = engine.film_comic(vid)
    elif action == "cancel":
        engine.cancel_video(vid)
    elif action == "posted":
        engine.posted_by_hand(vid)
    elif action == "restage":
        engine.restage(vid)
    elif action == "replot":
        told = engine.replot(vid)
    elif action == "dubbed":
        db.run("UPDATE outputs SET status='done' WHERE video_id=? AND kind='dub'", vid)
    else:
        raise HTTPException(404)
    engine.kick()
    return {"ok": True, "text": told}


class Ref(BaseModel):
    t: str
    id: int


class Say(BaseModel):
    text: str = ""
    files: list[int] = []
    refs: list[Ref] = []


@web.get("/api/chat", dependencies=OWNER)
def chat_list(channel: int = 0, project: int = 0):
    return chat.messages(channel, project)


@web.post("/api/chat", dependencies=OWNER)
def chat_send(b: Say, channel: int = 0, project: int = 0):
    return {"id": chat.send(b.text, channel, project, b.files, [r.model_dump() for r in b.refs])}


@web.get("/api/mentions", dependencies=OWNER)
def mentions(q: str = "", project: int = 0, channel: int = 0):
    return attach.find(q[:60], project)


@web.post("/api/chat/files", dependencies=OWNER)
async def chat_upload(req: Request, name: str):
    cap = attach.BIG[attach.kind_of(name)]
    return await _take_in(req, attach.folder(), cap, lambda tmp: attach.keep(tmp, name))


@web.get("/api/chat/files/{fid}", dependencies=OWNER)
def chat_file(fid: int, view: bool = False):
    f = attach.file(fid)
    if view:
        if not (p := attach.picture(f)) or not p.is_file():
            raise HTTPException(404)
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
    return FileResponse(attach.path(f), filename=f["name"], headers={"X-Content-Type-Options": "nosniff"})


@web.delete("/api/chat/files/{fid}", dependencies=OWNER)
def chat_file_drop(fid: int):
    attach.drop(fid)
    return {"ok": True}


class Answer(BaseModel):
    yes: bool


@web.post("/api/chat/{mid}/{n}", dependencies=OWNER)
def chat_confirm(mid: int, n: int, b: Answer):
    chat.confirm(mid, n, b.yes)
    return {"ok": True}


@web.post("/api/run/{kind}", dependencies=OWNER)
def run_now(kind: str, channel: int = 0, project: int = 0):
    if kind not in ("report", "stats", "strategy"):
        raise HTTPException(404)
    if config.get("paused"):
        raise ValueError("Hệ thống đang tạm dừng. Hãy bấm Bắt đầu trước.")
    d = engine.must_desk(channel, project)
    db.enqueue(*(engine.strategy_job(d) if kind == "strategy" else (kind, None if kind == "stats" else engine.key(d))))
    return {"ok": True}


@web.post("/api/ai/test", dependencies=OWNER)
def ai_test():
    mark, text = tools.ai_mark(), ai.test()
    config.put("ai_ok", mark)
    return {"text": text}


@web.get("/api/models/{what}", dependencies=OWNER)
def model_list(what: str, auth: str = "", again: bool = False):
    if what not in offers.ASK:
        raise HTTPException(404)
    return offers.offered(what, auth, again)


@web.get("/api/ai/login/{which}", dependencies=OWNER)
def ai_login_state(which: str, account: int = 0):
    return {"ok": tools.signed_in(which, account)}


@web.post("/api/ai/login/{which}", dependencies=OWNER)
def ai_login(which: str, account: int = 0):
    tools.login(which, account)
    return {"ok": True}


# ---- nhiều tài khoản cho mỗi dịch vụ AI ---------------------------------------
class Account(BaseModel):
    service: str
    name: str = ""
    key: str = ""


@web.get("/api/accounts", dependencies=OWNER)
def account_list():
    return accounts.public()


@web.get("/api/accounts/who", dependencies=OWNER)
def account_people():
    return tools.people()


@web.post("/api/accounts", dependencies=OWNER)
def account_add(b: Account):
    return {"id": accounts.add(b.service, b.name, b.key)}


@web.post("/api/accounts/{xid}/{act}", dependencies=OWNER)
def account_do(xid: int, act: str):
    if act == "first":
        accounts.prefer(xid)
    elif act == "check":
        return {"text": accounts.check(xid)}
    else:
        raise HTTPException(404)
    engine.kick()
    return {"ok": True}


@web.delete("/api/accounts/{xid}", dependencies=OWNER)
def account_drop(xid: int):
    accounts.remove(xid)
    return {"ok": True}


@web.post("/api/tools/{tool}", dependencies=OWNER)
def tool_install(tool: str):
    if tool == "check":
        tools.refresh_path()
    elif tool == "unity-test":
        tools.try_unity()
    else:
        tools.install(tool)
    return {"ok": True}


class Try(BaseModel):
    prompt: str = ""


@web.post("/api/gen/image", dependencies=OWNER)
def try_image(b: Try):
    t = time.time()
    f = gen.image(b.prompt.strip()[:1000] or "A cozy kitchen at sunrise, steam rising from a rice cooker, soft warm light, photo", False, again=True)
    return {"text": f"Tạo ảnh được, mất {time.time() - t:.0f} giây", "file": f.stem}


@web.get("/api/gen/image/{name}", dependencies=OWNER)
def show_image(name: str):
    f = db.DATA / "images" / f"{name}.png"
    if not name.isalnum() or not f.exists():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": "no-cache"})


@web.post("/api/gen/check/{what}", dependencies=OWNER)
def check_3d(what: str):
    if what not in gen.SERVICES:
        raise HTTPException(404)
    return {"text": gen.check(what)}


# ---- Hyper3D qua MCP -----------------------------------------------------------
@web.post("/api/hyper3d/login", dependencies=OWNER)
def hyper_login(req: Request):
    return {"url": hyper.login_url(req.headers.get("host", ""))}


@web.get("/api/hyper3d", dependencies=OWNER)
def hyper_tools():
    return {"tools": hyper.known()}


@web.get(hyper.BACK)
def hyper_callback(req: Request, code: str = "", state: str = "", error: str = "", iss: str = ""):
    if not signed_in(req):
        return RedirectResponse("/")
    try:
        if error or not code:
            raise ValueError("Bạn chưa đồng ý cho YouTool dùng Hyper3D" if error == "access_denied" else "Hyper3D báo: " + (error or "thiếu mã")[:100])
        a = hyper.finish(code, state, iss)
    except (ValueError, KeyError, httpx.HTTPError) as e:
        db.log(f"Chưa đăng nhập được Hyper3D: {e}", "error")
        return RedirectResponse("/?hyper3d=loi#caidat-hinh-hyper3d")
    try:
        said = hyper.check(a)
    except (ValueError, httpx.HTTPError) as e:  # đăng nhập xong nhưng chưa hỏi được công cụ, nút Kiểm tra sẽ hỏi lại
        db.log(f"Đã đăng nhập Hyper3D. {e}", "warn")
        return RedirectResponse("/?hyper3d=dangnhap#caidat-hinh-hyper3d")
    db.log(f"Đã đăng nhập Hyper3D qua MCP. {said}")
    return RedirectResponse("/?hyper3d=ok#caidat-hinh-hyper3d")


@web.get("/api/unity/test", dependencies=OWNER)
def unity_test_clip():
    f = db.DATA / "unity" / "test.mp4"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": "no-cache"})


@web.post("/api/voices/test", dependencies=OWNER)
def voice_test():
    mark, n = tools.voice_mark(), len(voice.list_voices())
    if not n:
        raise ValueError("Tài khoản ElevenLabs chưa có giọng nào. Hãy thêm một giọng vào My Voices.")
    config.put("voice_ok", mark)
    return {"text": f"Kết nối tốt, tài khoản có {n} giọng"}


@web.get("/api/voices", dependencies=OWNER)
def voices():
    return voice.list_voices()


@web.get("/api/mcp", dependencies=OWNER)
def mcp_info():
    return {"token": config.get("mcp_token")}


FILES = {"video": ("video_path", "video/mp4", "mp4"), "audio": ("audio_path", "audio/mp4", "m4a"), "srt": ("srt_path", "text/plain", "srt"), "thumb": ("thumb_path", "image/jpeg", "jpg")}


@web.get("/files/{oid}/{what}", dependencies=OWNER)
def files(oid: int, what: str, dl: int = 0, n: int = 0):
    o = db.one("SELECT * FROM outputs WHERE id=?", oid)
    path = o and what in FILES and o[FILES[what][0]]
    if path and what == "thumb" and n:
        path = str(engine.thumb_file(o["video_id"], o["language"], n))
    if not path or not Path(path).exists():
        raise HTTPException(404, "File không còn trên máy chủ")
    _, mime, ext = FILES[what]
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "no-cache"}, filename=f"video{o['video_id']}-{o['language']}.{ext}" if dl else None)


# ---- kết nối YouTube ------------------------------------------------------
class Chrome(BaseModel):
    channel: int | None = None


@web.post("/api/youtube/chrome", dependencies=OWNER)
def yt_chrome(b: Chrome):
    studio.open_login(b.channel)
    return {"ok": True}


class Pick(BaseModel):
    yt_id: str


@web.post("/api/youtube/chrome/pick", dependencies=OWNER)
def yt_pick(b: Pick):
    studio.pick(b.yt_id)
    engine.kick()
    return {"ok": True}


@web.get("/api/avatar/{yt_id}", dependencies=OWNER)
def avatar(yt_id: str):
    f = studio.avatar_file(yt_id) if re.fullmatch(r"UC[\w-]{1,40}", yt_id, re.A) else None
    if not f or not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@web.post("/api/channels/{cid}/scan", dependencies=OWNER)
def yt_scan(cid: int):
    studio.rescan(cid)
    return {"ok": True}


@web.post("/api/channels/{cid}/try", dependencies=OWNER)
def yt_try(cid: int):
    studio.try_post(cid)
    return {"ok": True}


@web.post("/api/youtube/connect", dependencies=OWNER)
def yt_connect(req: Request):
    host = req.headers.get("host", "")
    return {"url": youtube.auth_url(host), "paste": youtube.needs_paste(host)}


class ClientFile(BaseModel):
    text: str


@web.post("/api/youtube/client", dependencies=OWNER)
def yt_client(b: ClientFile):
    youtube.load_client(b.text)
    return {"ok": True}


class Paste(BaseModel):
    url: str


@web.post("/api/youtube/finish", dependencies=OWNER)
def yt_finish(b: Paste):
    qs = parse_qs(urlparse(b.url.strip()).query)
    if "code" not in qs:
        raise ValueError("Đường dẫn này không có mã xác nhận của Google")
    ch = youtube.finish_login(qs["code"][0], qs.get("state", [""])[0])
    engine.kick()
    return ch


@web.get("/oauth/callback")
def yt_callback(req: Request, code: str = "", state: str = "", error: str = ""):
    if not signed_in(req):
        return RedirectResponse("/")
    try:
        if error or not code:
            raise ValueError(f"{'Bạn chưa đồng ý cấp quyền trên màn hình Google' if error == 'access_denied' else 'Google báo: ' + (error or 'thiếu mã')}")
        youtube.finish_login(code, state)
        engine.kick()
        return RedirectResponse("/?kenh=ok#ketnoi")
    except (ValueError, youtube.YTError) as e:
        db.log(str(e), "error")
        return RedirectResponse("/?kenh=loi#ketnoi")


class Channel(BaseModel):
    language: str
    follows: int | None = None


@web.post("/api/channels/{cid}", dependencies=OWNER)
def channel(cid: int, b: Channel):
    if b.language not in config.LANGS:
        raise ValueError("Ngôn ngữ không được hỗ trợ")
    if b.follows:
        if db.one("SELECT 1 FROM projects WHERE channel_id=? AND status!='closed'", cid):
            raise ValueError("Kênh này đang có dự án. Hãy chuyển dự án sang kênh khác trước")
        to = db.one("SELECT follows FROM channels WHERE id=?", b.follows)
        if b.follows == cid or not to or to["follows"] or db.one("SELECT 1 FROM channels WHERE follows=?", cid):
            raise ValueError("Chỉ đăng bản dịch được từ một kênh có chiến dịch riêng, và kênh này không được có kênh khác đang theo")
        db.run("""DELETE FROM jobs WHERE status='queued' AND ((kind='strategy' AND ref=?) OR (kind IN('script','comic','render') AND ref IN(SELECT id FROM videos WHERE channel_id=?)))""", cid, cid)
    db.update("channels", cid, language=b.language, follows=b.follows or None)
    engine.kick()
    return {"ok": True}


@web.delete("/api/channels/{cid}", dependencies=OWNER)
def channel_remove(cid: int):
    ch = db.one("SELECT * FROM channels WHERE id=?", cid)
    if not ch:
        raise HTTPException(404)
    profile = studio.profile_of(cid)
    try:  # trả lại quyền cho Google, rồi xóa số liệu đã lấy từ kênh này
        if profile:  # kênh khác cùng Gmail còn dùng thì giữ phiên đăng nhập
            if db.one("SELECT COUNT(*) n FROM channels WHERE token=?", ch["token"])["n"] == 1:
                studio.forget(profile)
        else:
            httpx.post("https://oauth2.googleapis.com/revoke", data={"token": config.decrypt(ch["token"])}, timeout=15)
    except (httpx.HTTPError, RuntimeError):
        db.log("Chưa báo được cho Google thu hồi quyền. Hãy gỡ quyền tại myaccount.google.com/permissions", "warn")
    db.run("DELETE FROM stats WHERE ref=? OR ref IN(SELECT youtube_id FROM outputs WHERE channel_id=?)", ch["yt_id"], cid)
    db.run("UPDATE channels SET follows=NULL WHERE follows=?", cid)
    alone = not db.one("SELECT 1 FROM channels WHERE id!=?", cid)
    if not ch["follows"] and not alone:  # còn kênh khác thì việc của kênh này dừng hẳn, không chuyển sang kênh khác
        db.run("UPDATE goals SET status='closed' WHERE channel_id=? AND status='active' AND project_id IS NULL", cid)
        db.run("UPDATE campaigns SET status='archived' WHERE channel_id=? AND status='active'", cid)
        for v in db.q("SELECT id FROM videos WHERE channel_id=? AND status NOT IN('published','cancelled','demo_done')", cid):
            engine.cancel_video(v["id"])
        to = db.one("SELECT id FROM channels WHERE id!=? AND follows IS NULL ORDER BY is_main DESC,id", cid)["id"]
        db.run("UPDATE projects SET channel_id=?, status=CASE status WHEN 'active' THEN 'paused' ELSE status END WHERE channel_id=?", to, cid)  # giữ tư liệu, chờ chủ kênh chọn kênh mới
        db.run("UPDATE goals SET channel_id=? WHERE channel_id=? AND project_id IS NOT NULL", to, cid)
    if alone:  # kênh duy nhất: giữ kế hoạch cho kênh kết nối sau
        for t in ("goals", "campaigns", "videos", "projects"):
            db.run(f"UPDATE {t} SET channel_id=NULL WHERE channel_id=?", cid)
        db.run("UPDATE OR IGNORE reports SET channel_id=0 WHERE channel_id=?", cid)
    db.run("DELETE FROM chat WHERE channel_id=? AND project_id IS NULL", cid)
    db.run("DELETE FROM channels WHERE id=?", cid)
    if ch["is_main"]:
        db.run("UPDATE channels SET is_main=1 WHERE id=(SELECT MIN(id) FROM channels)")
    youtube._cache.pop(cid, None)
    db.log(f"Đã ngắt kết nối kênh {ch['title']}")
    return {"ok": True}


@web.get("/health")
def health():
    db.one("SELECT 1")
    return {"ok": True}


@web.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


async def app(scope, receive, send):
    """/mcp needs its access token; everything else goes to the dashboard."""
    if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
        got = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
        if not hmac.compare_digest(got.encode(), f"Bearer {config.get('mcp_token')}".encode()):
            await JSONResponse({"error": "unauthorized"}, 401)(scope, receive, send)
            return
        await mcp_app({**scope, "path": "/mcp"}, receive, send)
    else:
        async def secure(m):
            if m["type"] == "http.response.start":
                m["headers"] = [*m.get("headers", []), (b"x-frame-options", b"DENY"), (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"),
                                (b"content-security-policy", b"default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:")]
            await send(m)
        await web(scope, receive, secure)
