"""What the owner puts into a chat message besides words: files they attach, and things in YouTool they point at with @."""
import json
import re
import secrets
import shutil
import time
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

from . import config, db, engine, local, mcp_server, phases, project, recall

KINDS = {"image": (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"), "clip": local.KINDS["clip"], "doc": local.KINDS["doc"] + local.KINDS["code"] + (".log", ".srt", ".vtt", ".html", ".css", ".toml", ".sql")}
BIG = {"image": 40 << 20, "clip": 1 << 30, "doc": 20 << 20}
MOST, PICTURES, EACH, ALL = 8, 8, 14000, 40000
TYPE = {"image": "ảnh", "clip": "clip", "doc": "tài liệu"}


def kind_of(name: str) -> str:
    ext = Path(name).suffix.lower()
    if k := next((k for k, e in KINDS.items() if ext in e), None):
        return k
    raise ValueError(f"Chưa đọc được loại tệp {ext or 'này'}. Chat nhận ảnh, clip, PDF, Word, Excel và các tệp chữ")


def folder() -> Path:
    f = db.DATA / "chat"
    f.mkdir(parents=True, exist_ok=True)
    return f


def keep(tmp: Path, name: str) -> dict:
    """Open an uploaded file to prove it is what its name says, and make what the AI will look at. `tmp` is taken over."""
    name = " ".join(re.split(r"[\\/]", name)[-1].split())[-120:]
    kind = kind_of(name)
    out = folder() / (secrets.token_hex(10) + (".jpg" if kind == "image" else Path(name).suffix.lower()))
    if kind == "image":
        try:
            with Image.open(tmp) as im:
                im = ImageOps.exif_transpose(im)
                im.thumbnail((2000, 2000))
                if im.mode != "RGB":  # nền trong suốt thành trắng, không thành đen
                    im, a = Image.new("RGB", im.size, "white"), im.convert("RGBA")
                    im.paste(a, mask=a.getchannel("A"))
                im.save(out, quality=90)
        except (OSError, ValueError, Image.DecompressionBombError):
            raise ValueError(f"Không mở được ảnh {name}") from None
    else:
        tmp.replace(out)
        try:
            if kind == "clip":
                local._frames(out, _seconds(out)).save(out.with_suffix(".jpg"), quality=88)
            elif not local.text(out).strip():
                raise ValueError(f"{name} không có chữ nào đọc được. Nếu là bản chụp, hãy gửi dạng ảnh")
        except FileNotFoundError:
            _wipe(out)
            raise ValueError("Cần cài ffmpeg trước khi gửi clip, trong Cài đặt > Dựng video > Phần mềm") from None
        except ValueError as e:
            _wipe(out)
            raise ValueError(str(e).replace(out.name, name)) from None
        except Exception:
            _wipe(out)
            raise ValueError(f"Không đọc được {name}") from None
    return {"id": db.insert("chat_files", name=name, kind=kind, file=out.name), "name": name, "kind": kind}


def _seconds(p: Path) -> float:
    import subprocess
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width:format=duration", "-of", "json", str(p)], capture_output=True, text=True, timeout=60)
    d = json.loads(r.stdout or "{}")
    if not d.get("streams"):
        raise ValueError("no video")
    return float(d["format"]["duration"])


def _wipe(p: Path):
    for f in (p, p.with_suffix(".jpg")):
        f.unlink(missing_ok=True)


def file(fid) -> dict:
    f = db.one("SELECT * FROM chat_files WHERE id=?", fid)
    if not f or not (folder() / f["file"]).is_file():
        raise ValueError("Tệp này không còn nữa")
    return f


def path(f) -> Path:
    return folder() / f["file"]


def picture(f) -> Path | None:
    return path(f).with_suffix(".jpg") if f["kind"] != "doc" else None


def drop(fid):
    f = db.one("SELECT * FROM chat_files WHERE id=? AND chat_id IS NULL", fid)
    if f:
        db.run("DELETE FROM chat_files WHERE id=?", fid)
        _wipe(path(f))


def sweep():
    """Files never sent, and files of conversations that are gone."""
    for f in db.q("SELECT * FROM chat_files WHERE chat_id IS NULL AND created<? OR chat_id IS NOT NULL AND chat_id NOT IN(SELECT id FROM chat)", time.time() - 86400):
        db.run("DELETE FROM chat_files WHERE id=?", f["id"])
        _wipe(path(f))


def read(fid: int, where: str, start: int = 0) -> dict:
    """The words of a file from this conversation. `where`: SQL of the conversation."""
    f = file(fid)
    if not db.one(f"SELECT 1 FROM chat WHERE id=? AND {where}", f["chat_id"]):
        raise ValueError("Tệp này không thuộc cuộc trò chuyện này")
    if f["kind"] != "doc":
        return {"tep": f["name"], "loai": TYPE[f["kind"]]}
    t, start = local.text(path(f)), max(0, start)
    return {"tep": f["name"], "noi_dung": t[start:start + EACH], "tong_ky_tu": len(t), **({"doc_tiep_tu": start + EACH} if len(t) > start + EACH else {})}


def save(fid: int, where: str, pid: int, logo: bool, note: str) -> str:
    """Put a file from the conversation into a project: pictures and clips as material, documents as knowledge."""
    read(fid, where)
    f, name = file(fid), project.get(pid)["name"]
    if f["kind"] == "doc":
        t = local.text(path(f)).strip()
        parts = [t[i:i + phases.NOTE - 500] for i in range(0, len(t), phases.NOTE - 500)]
        if len(parts) > 20:
            raise ValueError("Tài liệu quá dài để lưu cả vào kiến thức. Hãy để nó trong một thư mục rồi cho dự án đọc thư mục đó")
        for i, x in enumerate(parts):
            phases.save_note(pid, Path(f["name"]).stem[:120] + (f" ({i + 1})" if len(parts) > 1 else ""), x, source="file")
        return f"Đã lưu {f['name']} vào Kiến thức của dự án {name}"
    tmp = project.folder(pid) / f"tai-{secrets.token_hex(8)}"
    shutil.copyfile(path(f), tmp)
    try:
        aid = project.add_file(pid, tmp, Path(f["name"]).stem + path(f).suffix, logo, note)
    finally:
        for x in tmp.parent.glob(tmp.name + "*"):
            x.unlink(missing_ok=True)
    return f"Đã lưu {f['name']} vào Tư liệu của dự án {name}, số {aid}"


# ---- nhắc tới bằng @ ---------------------------------------------------------------
NAMES = {"project": "Dự án", "video": "Video", "character": "Nhân vật", "asset": "Tư liệu", "model": "Mô hình 3D", "file": "Tệp trong máy", "note": "Kiến thức", "phase": "Phase", "step": "Bước", "goal": "Mục tiêu", "channel": "Kênh"}
ACTOR = "kind='model' AND state='done' AND role IN('character','creature')"
# loại: (bảng, cột tên, điều kiện thêm, cột dự án)
SOURCE = {"project": ("projects", "name", "status!='closed'", "id"), "video": ("videos", "title", "status!='cancelled'", "project_id"), "character": ("files", "name", ACTOR, "project_id"),
          "asset": ("assets", "name", "1", "project_id"), "model": ("files", "name", f"kind='model' AND state IN('seen','done') AND NOT({ACTOR})", "project_id"), "file": ("files", "rel", "kind!='model' AND state!='skip'", "project_id"),
          "note": ("notes", "title", "1", "project_id"), "phase": ("phases", "name", "status!='dropped'", "project_id"), "step": ("steps", "title", "status!='dropped'", "project_id"), "goal": ("goals", "text", "status!='closed'", "project_id"),
          "channel": ("channels", "title", "1", None)}


def _name(t: str, r: dict) -> str:
    n = r[SOURCE[t][1]] or (local._stem(r["rel"]) if t in ("character", "model") else "")
    return " ".join((n.rsplit("/", 1)[-1] if t == "file" else n).replace("@", " ").split())[:60].strip()


def _row(t: str, xid) -> dict | None:
    if t not in SOURCE:
        return None
    table, _, cond, _ = SOURCE[t]
    return db.one(f"SELECT * FROM {table} WHERE id=? AND {cond}", xid)


def _shown(t: str, r: dict, projects: dict, here) -> dict:
    pid = r["id"] if t == "project" else r.get("project_id")
    img = f"/api/projects/{pid}/models/{r['id']}" if t in ("character", "model") and local._shot(pid, r["id"]).exists() else f"/api/projects/{pid}/files/{r['id']}" if t == "asset" else ""
    to = {"project": f"duan-{pid}", "video": f"video-{r['id']}", "character": f"duan-{pid}-nhanvat-{r['id']}", "channel": "caidat-kenh", "note": f"duan-{pid}-kienthuc"}.get(t) or (f"duan-{pid}-" + ("kehoach" if t in ("phase", "step", "goal") else "tulieu") if pid else "duan-0")
    sub = [NAMES[t]] + ([projects[pid]] if t != "project" and pid in projects and pid != here else []) + ([r["rel"].rsplit("/", 1)[0][-40:]] if t == "file" and "/" in r["rel"] else [])
    return {"t": t, "id": r["id"], "name": _name(t, r), "sub": " · ".join(sub), "img": img, "to": to}


def find(q: str = "", pid: int = 0, limit=24) -> list[dict]:
    """Things whose name matches what the owner typed after @, the open project's first."""
    want, names, out = local._plain(q).split(), {p["id"]: p["name"] for p in db.q("SELECT id,name FROM projects")}, []
    order = ["video", "character", "asset", "phase", "step", "model", "note", "file", "goal", "project", "channel"] if pid else ["project", "video", "character", "channel", "asset", "model", "note", "phase", "step", "file", "goal"]
    for t in order:
        table, col, cond, own = SOURCE[t]
        extra = ",rel,project_id" if table == "files" else "" if own in (None, "id") else ",project_id"
        sql, args = f"SELECT id,{col}{extra if col != 'rel' else ',project_id'} FROM {table} WHERE {cond}", []
        if pid and own and own != "id":
            sql, args = sql + f" AND {own}=?", [pid]
        elif own and own != "id":
            sql += f" AND ({own} IS NULL OR {own} IN(SELECT id FROM projects WHERE status!='closed'))"
        if not want and t in ("model", "file", "goal", "step", "note"):
            continue
        hits = []
        for r in db.q(sql + (" ORDER BY use DESC,id" if table == "files" else " ORDER BY id DESC"), *args):
            n = local._plain(_name(t, r))
            if n and all(w in n for w in want):
                hits.append((not want or not n.startswith(want[0]), r))
                if not want and len(hits) >= 5:
                    break
        out += [_shown(t, r, names, pid) for _, r in sorted(hits, key=lambda h: h[0])[:6 if want else 5]]
    return out[:limit]


def resolve(refs: list, text: str) -> list[dict]:
    """Only what still stands in the message and still exists."""
    names, out = {p["id"]: p["name"] for p in db.q("SELECT id,name FROM projects")}, []
    for x in refs[:20]:
        r = _row(str(x.get("t")), x.get("id")) if isinstance(x, dict) and isinstance(x.get("id"), int) else None
        if r and f"@{_name(x['t'], r)}" in text and not any(o["t"] == x["t"] and o["id"] == r["id"] for o in out):
            out.append(_shown(x["t"], r, names, 0) | {"project": r["id"] if x["t"] == "project" else r.get("project_id")})
    return out


def details(x: dict, here=None) -> dict:
    """What the AI should know about one mentioned thing, without having to look it up. here: the project whose state is sent anyway."""
    r, pid = _row(x["t"], x["id"]), x.get("project")
    head = {"nhac": "@" + x["name"], "loai": NAMES[x["t"]], "so": x["id"], **({"du_an": pid} if pid and x["t"] != "project" else {})}
    if not r:
        return head | {"ghi_chu": "không còn nữa"}
    if x["t"] == "project":
        if pid == here:
            return head | {"ghi_chu": "chi tiết ở phần tình trạng, du_an và ke_hoach"}
        return head | {"mo_ta": r["brief"][:3000], "khan_gia": r["audience"], "trang_thai": r["status"], "ke_hoach": recall.plan(phases.outline(pid))}
    if x["t"] == "video":
        v = mcp_server.get_video(r["id"])
        return head | {"chi_tiet": ({k: v[k] for k in ("title", "angle", "format", "status", "error", "script", "outputs")} | {"gio_dang": f"{datetime.fromtimestamp(v['publish_at'], config.tz()):%Y-%m-%d %H:%M}" if v["publish_at"] else ""})}
    if x["t"] in ("character", "model"):
        voices = db.loads(project.get(pid)["settings"], {}).get("giong", {})
        return head | {"dung_trong_video": f"m{r['id']}", "la_gi": r["what"], "vai": r["role"], "file": r["rel"], **({"da_chon_giong_cho": [k for k, v in voices.items() if str(r["id"]) in v]} if x["t"] == "character" else {})}
    if x["t"] == "asset":
        return head | {"dung_trong_video": str(r["id"]), "kieu": r["kind"], "ghi_chu": r["note"], "co": f"{r['width']}x{r['height']}", "giay": r["duration"]}
    if x["t"] == "file":
        try:
            return head | local.read(pid, r["id"])
        except ValueError as e:
            return head | {"ghi_chu": str(e)}
    if x["t"] == "channel":
        return head | {"ten": r["title"], "handle": r["handle"], "ngon_ngu": r["language"], "trang_thai": r["status"], "cai_dat": db.loads(r["settings"], {})}
    return head | {k: r[k] for k in ("text", "title", "goal", "detail", "status", "result", "metric", "target") if r.get(k)}


def look(x: dict) -> Path | None:
    """The picture of a mentioned thing, so the AI sees it too."""
    pid = x.get("project")
    try:
        p = local._shot(pid, x["id"]) if x["t"] in ("character", "model") else project.preview(pid, x["id"]) if x["t"] == "asset" else local.real(_row("file", x["id"])) if x["t"] == "file" and _row("file", x["id"])["kind"] == "image" else None
        if not p or not p.is_file():
            return None
        if p.suffix.lower() in (".jpg", ".jpeg", ".png") and p.stat().st_size < 3 << 20:
            return p
        small = folder() / f"xem-{x['t']}-{int(x['id'])}.jpg"
        with Image.open(p) as im:
            im.thumbnail((1600, 1600))
            im.convert("RGB").save(small, quality=88)
        return small
    except Exception:  # không có hình thì vẫn còn lời mô tả
        return None


def brief(files: list[dict], refs: list[dict], older: list[dict] = (), here=None) -> tuple[str, list[Path]]:
    """The part of the prompt about attachments and mentions, and the pictures that go with it."""
    pics, told, left = [], [], ALL
    for f in files:
        d = {"so": f["id"], "ten": f["name"], "loai": TYPE[f["kind"]]}
        if (p := picture(f)) and p.is_file() and len(pics) < PICTURES:
            pics.append(p)
            d["hinh_thu"] = len(pics)
            if f["kind"] == "clip":
                d["ghi_chu"] = "hình là ba khung lấy từ đầu, giữa và cuối clip"
        elif f["kind"] == "doc":
            t = local.text(path(f))
            n = min(EACH, left)
            left -= min(n, len(t))
            d |= {"noi_dung": t[:n], "tong_ky_tu": len(t), **({"doc_tiep_tu": n} if len(t) > n else {})}
        told.append(d)
    for f in older:
        if (p := picture(f)) and p.is_file() and len(pics) < PICTURES:
            pics.append(p)
            told.append({"so": f["id"], "ten": f["name"], "loai": TYPE[f["kind"]], "hinh_thu": len(pics), "ghi_chu": "gửi ở tin nhắn trước"})
    seen = []
    for x in refs:
        d = details(x, here)
        if len(pics) < PICTURES and (p := look(x)):
            pics.append(p)
            d["hinh_thu"] = len(pics)
        seen.append(d)
    out = ""
    if told:
        out += "\nTệp chủ kênh gửi kèm:\n" + engine.data(told)
    if seen:
        out += "\nNhững thứ chủ kênh nhắc tới bằng @ trong tin nhắn:\n" + engine.data(json.dumps(seen, ensure_ascii=False, default=str, indent=1)[:60000])
    return out, pics
