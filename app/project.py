"""Projects: one per product, with its own material, goals, plan and videos, posted to a channel the owner picks."""
import json
import re
import subprocess
import time
from pathlib import Path

from PIL import Image

from . import activity, acting, config, db, engine, media, phases

KINDS = {"image": (".png", ".jpg", ".jpeg", ".webp"), "clip": (".mp4", ".mov", ".mkv", ".webm", ".avi")}
BIG = {"logo": 20 << 20, "image": 40 << 20, "clip": 4 << 30}
KEYS = ("niche", "forbidden", "videos_per_week", "publish_hour")


def get(pid) -> dict:
    p = db.one("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise ValueError("Không có dự án này")
    return p


def _clean(name, brief, audience, links) -> dict:
    name = " ".join(name.split())
    if not name or len(name) > 100:
        raise ValueError("Tên dự án cần từ 1 đến 100 ký tự")
    urls = [x for x in re.split(r"[\s,]+", links) if x]
    if bad := next((x for x in urls if not re.match(r"https?://[^\s<>\"]+\.[^\s<>\"]+", x)), None):
        raise ValueError(f"Liên kết chưa đúng: {bad[:60]}. Cần bắt đầu bằng https://")
    return {"name": name, "brief": brief.strip()[:8000], "audience": audience.strip()[:1000], "links": "\n".join(urls[:8])}


def create(name: str, brief="", audience="", links="", channel=0, goal="", per_week=2) -> int:
    c = _clean(name, brief, audience, links)
    if db.one("SELECT 1 FROM projects WHERE name=? COLLATE NOCASE AND status!='closed'", c["name"]):
        raise ValueError("Đã có dự án tên này")
    ch = engine.must_channel(channel)
    pid = db.insert("projects", channel_id=engine.key(ch), settings=json.dumps({"videos_per_week": config.validate("videos_per_week", per_week)}), **c)
    if goal.strip():
        db.insert("goals", channel_id=engine.key(ch), project_id=pid, text=goal.strip()[:500])
    db.log(f"Đã tạo dự án {c['name']}{engine.at(ch)}")
    return pid


def save(pid, name: str, brief="", audience="", links="", channel=None, style=None, kids=None):
    p, c = get(pid), _clean(name, brief, audience, links)
    if db.one("SELECT 1 FROM projects WHERE name=? COLLATE NOCASE AND status!='closed' AND id!=?", c["name"], pid):
        raise ValueError("Đã có dự án tên này")
    if channel and channel != p["channel_id"]:
        move(p, channel)
    if style is not None:
        if style not in ("", "story", "explain"):
            raise ValueError("Kiểu video không hợp lệ")
        c["settings"] = json.dumps({**db.loads(p["settings"], {}), "style": style}, ensure_ascii=False)
    if kids is not None:
        c["settings"] = json.dumps({**db.loads(c.get("settings") or p["settings"], {}), "kids": bool(kids)}, ensure_ascii=False)
    db.update("projects", pid, **c)


def move(p, cid):
    """Post this project on another channel from now on. What was already published stays where it is."""
    new, old = db.one("SELECT * FROM channels WHERE id=?", cid), engine.channel(p["channel_id"])
    if not new or new["follows"]:
        raise ValueError("Chọn một kênh có nội dung riêng, không phải kênh đăng bản dịch")
    vids = db.q("SELECT id,script FROM videos WHERE project_id=? AND status NOT IN('published','cancelled')", p["id"])
    if any(engine.busy(v["id"]) for v in vids):
        raise ValueError("Một video của dự án đang được dựng hoặc đang đăng. Hãy thử lại sau vài phút")
    if engine.main_lang(new) != engine.main_lang(old) and any(v["script"] for v in vids):
        raise ValueError("Hai kênh khác ngôn ngữ. Hãy hủy các video đã viết kịch bản của dự án rồi chuyển")
    for v in vids:
        db.update("videos", v["id"], channel_id=cid)
    for t in ("goals", "campaigns"):
        db.run(f"UPDATE {t} SET channel_id=? WHERE project_id=?", cid, p["id"])
    db.update("projects", p["id"], channel_id=cid)


def set_status(pid, status: str):
    p = get(pid)
    if status not in ("active", "paused", "closed"):
        raise ValueError("Trạng thái không hợp lệ")
    if status == "closed":  # tư liệu và video đã đăng vẫn giữ
        for v in db.q("SELECT id FROM videos WHERE project_id=? AND status NOT IN('published','cancelled','demo_done')", pid):
            if not engine.busy(v["id"]):
                engine.cancel_video(v["id"])
        phases.drop_open(pid)
    if p["status"] == "closed" and (not p["channel_id"] or not db.one("SELECT 1 FROM channels WHERE id=? AND follows IS NULL", p["channel_id"])):
        db.update("projects", pid, channel_id=engine.key(engine.channel()))
    db.update("projects", pid, status=status)
    if status != "active":
        activity.stop(pid)
    db.log(f"Dự án {p['name']}: " + {"active": "đang chạy", "paused": "tạm dừng", "closed": "đã kết thúc"}[status])


# ---- tư liệu ----------------------------------------------------------------
def folder(pid) -> Path:
    f = db.DATA / "projects" / str(int(pid))
    f.mkdir(parents=True, exist_ok=True)
    return f


def kind_of(name: str) -> str:
    ext = Path(name).suffix.lower()
    k = next((k for k, e in KINDS.items() if ext in e), None)
    if not k:
        raise ValueError("Chỉ nhận ảnh PNG, JPG, WEBP và clip MP4, MOV, MKV, WEBM, AVI")
    return k


def add_file(pid, tmp: Path, name: str, logo=False, note="") -> int:
    """Check an uploaded file by really opening it, then keep it. `tmp` is taken over."""
    name = Path(name.replace("\\", "/")).name[:120]
    kind = kind_of(name)
    if logo and kind != "image":
        raise ValueError("Logo cần là ảnh PNG, JPG hoặc WEBP")
    dur = None
    if kind == "image":
        try:
            im = Image.open(tmp)
            im.load()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise ValueError(f"Không mở được ảnh {name}") from None
        im.thumbnail((3840, 3840))
        out = tmp.with_suffix(".png" if logo or im.mode in ("RGBA", "LA", "P") else ".jpg")
        (im.convert("RGBA") if out.suffix == ".png" else im.convert("RGB")).save(out, **({} if out.suffix == ".png" else {"quality": 93}))
        w, h = im.size
    else:
        try:
            p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:stream_side_data=rotation:format=duration", "-of", "json", str(tmp)],
                               capture_output=True, text=True, timeout=60)
        except FileNotFoundError:
            raise ValueError("Cần cài ffmpeg trước khi thêm clip, trong Cài đặt > Dựng video > Phần mềm") from None
        d = db.loads(p.stdout, {})
        try:
            s, dur = d["streams"][0], float(d["format"]["duration"])
            w, h = s["width"], s["height"]
        except (KeyError, IndexError, ValueError):
            raise ValueError(f"Không đọc được clip {name}") from None
        if any(abs(int(x.get("rotation", 0))) % 180 == 90 for x in s.get("side_data_list", [])):  # quay bằng điện thoại
            w, h = h, w
        out = tmp.with_suffix(Path(name).suffix.lower())
        tmp.replace(out)
    if logo:
        for a in db.q("SELECT id FROM assets WHERE project_id=? AND kind='logo'", pid):
            remove(pid, a["id"])
    aid = db.insert("assets", project_id=pid, kind="logo" if logo else kind, file="", name=name, note=note.strip()[:500], width=w, height=h, duration=dur)
    dst = folder(pid) / f"{aid}{out.suffix}"
    out.replace(dst)
    db.update("assets", aid, file=dst.relative_to(db.DATA).as_posix())
    return aid


def asset(pid, aid) -> dict:
    a = db.one("SELECT * FROM assets WHERE id=? AND project_id=?", aid, pid)
    if not a:
        raise ValueError("Không có tư liệu này")
    return a


def remove(pid, aid):
    a = asset(pid, aid)
    db.run("DELETE FROM assets WHERE id=?", aid)
    for f in (db.DATA / a["file"], folder(pid) / f"{aid}-nho.jpg"):
        f.unlink(missing_ok=True)


def preview(pid, aid) -> Path:
    """A small still for the dashboard."""
    a = asset(pid, aid)
    out = folder(pid) / f"{aid}-nho.jpg"
    if not out.exists():
        src = db.DATA / a["file"]
        if a["kind"] == "clip":
            media.ff("-ss", min(a["duration"] / 3, 20), "-i", src, "-frames:v", 1, "-vf", "scale=480:-2", out)
        elif a["kind"] == "logo":
            return src
        else:
            im = Image.open(src).convert("RGB")
            im.thumbnail((480, 480))
            im.save(out, quality=85)
    return out


def public() -> list[dict]:
    """Everything the dashboard shows about projects."""
    from . import local
    out = []
    for p in db.q("SELECT * FROM projects ORDER BY status='closed',id"):
        d = engine.desk(pid=p["id"])
        row = {k: p[k] for k in ("id", "name", "brief", "audience", "links", "channel_id", "status")}
        row["files"] = db.q("SELECT id,kind,name,note,width,height,duration FROM assets WHERE project_id=? ORDER BY id", p["id"])
        row["published"] = engine.progress("videos", d)
        row["next"] = db.one(f"SELECT COUNT(*) n, MIN(publish_at) at FROM videos WHERE status IN {engine.LIVE} AND {engine.mine(d)}")
        row["folders"] = local.public(p["id"])
        row["phases"], row["notes"] = phases.public(p["id"]), phases.notes(p["id"])
        if p["status"] != "closed":
            own = db.loads(p["settings"], {})
            row |= {"style": own.get("style", ""), "kids": bool(own.get("kids")), "acts": acting.style(p), "goals": engine.goals(d), "campaign": engine.campaign(d), "settings": {k: own.get(k, "") if k in ("niche", "forbidden") else engine.cfg(d, k) for k in KEYS}}
        out.append(row)
    return out


def sweep():
    """Uploads cut off half way."""
    for f in (db.DATA / "projects").glob("*/tai-*"):
        if f.stat().st_mtime < time.time() - 86400:
            f.unlink(missing_ok=True)
