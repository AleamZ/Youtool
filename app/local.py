"""Folders on this computer that a project reads from: documents, pictures, clips and the game's 3D models.
Everything here only reads. The AI can reach files of the linked folders alone, and never ones that look like keys."""
import csv
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import zipfile
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree

from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import Field

from . import ai, config, db, engine, media, project
from .schemas import M

KINDS = {"doc": (".md", ".txt", ".pdf", ".docx", ".xlsx", ".csv", ".rst"), "code": (".cs", ".json", ".asset", ".xml", ".yaml", ".yml", ".gd", ".lua", ".js", ".ts", ".py", ".cpp", ".h", ".tsv", ".ini"),
         "image": (".png", ".jpg", ".jpeg", ".webp"), "clip": (".mp4", ".mov", ".mkv", ".webm", ".avi"), "model": (".fbx", ".obj", ".glb", ".gltf")}
MOST = {"doc": 20 << 20, "code": 400 << 10, "image": 60 << 20, "clip": 1 << 30, "model": 150 << 20}  # file lớn hơn thì bỏ qua
SKIP_DIRS = {"library", "temp", "logs", "obj", "build", "builds", "node_modules", "usersettings", "packages", "packagecache", "__pycache__", "venv", "backend", "server", "secrets", "textmesh pro", "_recovery",
             "$recycle.bin", "system volume information"}
SECRET = re.compile(r"(^|[._\- ])(env|secrets?|credentials?|passwords?|matkhau|mat-khau|private|keystore|service[_-]?account|id_rsa|id_ed25519|tokens?)([._\- ]|$)|google-services|\.(pem|key|p12|pfx|jks|keystore|kdbx|ppk)$", re.I)
TEXTURE = re.compile(r"(_|-| )(n|nrm|normal|normals|ao|orm|rough|roughness|metal|metallic|metalness|mask|height|emis|emission|emissive|spec|specular|albedo|basecolor|base_color|diffuse|diff|col|lut|lightmap|tex|texture|uv|atlas|sdf)\d*$", re.I)
REDACT = [re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), re.compile(r"\b(sk-[\w-]{12,}|AIza[\w-]{20,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|AKIA[A-Z0-9]{12,}|xox[abp]-[\w-]{10,}|eyJ[\w-]{15,}\.[\w-]+\.?[\w-]*)"),
          re.compile(r"""(?i)((?:api[_-]?key|secret|token|passw(?:or)?d|pwd|private[_-]?key|access[_-]?key|authorization|bearer|mật khẩu)["']?\s*(?:[:=]|\bis\b|\blà\b)?\s*["']?)(?=[^\s"',;]*[\d])[\w\-+/=.]{8,}""")]
MAX_FOLDERS, MAX_FILES, SHEET, COLS, CELL = 5, 30000, 40, 8, 190
LOCK = threading.RLock()


class Pick(M):
    docs: list[int] = Field(description="Số của tài liệu nên đọc")
    code: list[int] = Field(description="Số của file dữ liệu hoặc mã nên đọc")
    image_dirs: list[int] = Field(description="Số của thư mục ảnh nên xem")
    clips: list[int] = Field(description="Số của clip nên xem")
    model_dirs: list[int] = Field(description="Số của các thư mục mô hình, quan trọng với người xem đứng trước")


class DocNote(M):
    file: int
    text: str = Field(description="Điều rút ra, dưới 350 từ; '' nếu file không có gì đáng lưu")


class DocNotes(M):
    notes: list[DocNote]


class Seen(M):
    n: int = Field(description="Số ghi trên ô")
    name: str = Field(description="Tên gọi ngắn cho người xem hiểu")
    what: str = Field(description="Một câu: đây là gì, trông thế nào")
    use: int = Field(description="0-5: đáng đưa vào video đến đâu")
    logo: bool = Field(description="True nếu là logo hoặc tên game dạng ảnh, dùng đóng góc video được")


class SeenModel(Seen):
    right: bool = Field(description="True nếu mặt trước (khuôn mặt, cửa chính) hiện ở hình bên phải của ô; không rõ thì False")
    role: Literal["character", "creature", "building", "prop", "part"] = Field(description="character: nhân vật có mặt người hoặc diễn được như người; creature: con vật; building: nhà, cổng, tượng, vòm lớn; prop: cây, đá, đèn, đồ vật đứng riêng; part: mảnh ghép tường, cột, mái, sàn hoặc đồ đeo")


class SeenModels(M):
    items: list[SeenModel]


class SeenAll(M):
    items: list[Seen]


# ---- chọn thư mục --------------------------------------------------------------
def _inside(a: Path, b: Path) -> bool:
    return a == b or b in a.parents


def check(path: str) -> Path:
    """A folder the owner may link. Whole drives, system folders and YouTool's own data hold private things no video needs."""
    path = path.strip().strip('"')
    if not path or path.startswith(("\\\\", "//")) or not os.path.isabs(path):
        raise ValueError("Hãy chọn một thư mục trên máy này, ví dụ D:\\Game\\ten-game")
    p = Path(path).resolve()
    if not p.is_dir():
        raise ValueError("Không thấy thư mục này trên máy đang chạy YouTool")
    home = Path.home().resolve()
    if p == p.parent or _inside(home, p):
        raise ValueError("Thư mục này quá rộng. Hãy chọn đúng thư mục của sản phẩm")
    system = [Path(x).resolve() for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA", "LOCALAPPDATA") if (x := os.environ.get(k))] if os.name == "nt" else [Path(x) for x in ("/etc", "/proc", "/sys", "/dev", "/usr", "/var", "/boot")]
    if any(_inside(p, s) for s in system):
        raise ValueError("Đây là thư mục của hệ thống, không thể thêm")
    if _inside(p, db.DATA) or _inside(db.DATA, p):
        raise ValueError("Thư mục này chứa dữ liệu riêng của YouTool, không thể thêm")
    return p


def browse(path: str = "") -> dict:
    """Folder names for the picker on the dashboard."""
    if not path:
        roots = os.listdrives() if os.name == "nt" else ["/"]
        return {"path": "", "up": None, "ok": False, "dirs": [{"name": r, "path": r} for r in roots] + [{"name": "Thư mục của bạn", "path": str(Path.home())}]}
    p = Path(path)
    if path.startswith(("\\\\", "//")) or not p.is_absolute() or not p.is_dir():
        raise ValueError("Không mở được thư mục này")
    dirs = []
    try:
        for e in os.scandir(p):
            try:
                if e.is_dir() and not e.name.startswith((".", "$")):
                    dirs.append({"name": e.name, "path": e.path})
            except OSError:
                pass
    except OSError:
        raise ValueError("Windows không cho mở thư mục này" if os.name == "nt" else "Không có quyền mở thư mục này") from None
    try:
        ok = bool(check(str(p)))
    except ValueError:
        ok = False
    return {"path": str(p), "up": "" if p == p.parent else str(p.parent), "ok": ok, "dirs": sorted(dirs, key=lambda d: d["name"].lower())[:500]}


def add(pid, path: str) -> int:
    project.get(pid)
    p = check(path)
    with LOCK:
        have = db.q("SELECT path FROM folders WHERE project_id=?", pid)
        if any(_inside(p, Path(f["path"])) or _inside(Path(f["path"]), p) for f in have):
            raise ValueError("Thư mục này đã có trong dự án, hoặc nằm trong một thư mục đã thêm")
        if len(have) >= MAX_FOLDERS:
            raise ValueError(f"Mỗi dự án tối đa {MAX_FOLDERS} thư mục")
        fid = db.insert("folders", project_id=pid, path=str(p))
    db.log(f"Đã cho dự án đọc thư mục {p}")
    db.enqueue("folder_scan", fid)
    return fid


def folder(pid, fid) -> dict:
    f = db.one("SELECT * FROM folders WHERE id=? AND project_id=?", fid, pid)
    if not f:
        raise ValueError("Dự án không có thư mục này")
    return f


def rescan(pid, fid):
    folder(pid, fid)
    db.run("DELETE FROM jobs WHERE kind IN('folder_scan','folder_look') AND ref=? AND status='failed'", fid)
    db.run("UPDATE files SET state='look',what='' WHERE folder_id=? AND state='error'", fid)
    db.update("folders", fid, error="")
    db.enqueue("folder_scan", fid)


def unlink(pid, fid):
    """Forget a folder. Files on disk are never touched; pictures and notes already taken stay in the project."""
    f = folder(pid, fid)
    with LOCK:
        for x in db.q("SELECT id FROM files WHERE folder_id=? AND kind='model'", fid):
            _drop(pid, x["id"])
        db.run("DELETE FROM files WHERE folder_id=?", fid)
        db.run("DELETE FROM folders WHERE id=?", fid)
        db.run("DELETE FROM jobs WHERE kind IN('folder_scan','folder_look') AND ref=? AND status!='running'", fid)
    db.log(f"Dự án thôi đọc thư mục {f['path']}")


def _shot(pid, xid) -> Path:
    d = project.folder(pid) / "models"
    d.mkdir(exist_ok=True)
    return d / f"{int(xid)}.jpg"


def _back(shot: Path) -> Path:
    return shot.with_suffix(".sau.jpg")


def _drop(pid, xid):
    _shot(pid, xid).unlink(missing_ok=True)
    _back(_shot(pid, xid)).unlink(missing_ok=True)
    for f in _shot(pid, xid).parent.glob(f"{int(xid)}-mat-*"):
        f.unlink(missing_ok=True)


def _pair(shot: Path) -> Image.Image:
    """Both sides of a model next to each other, so the AI can tell which one is its front."""
    im = Image.new("RGB", (CELL * 2, CELL))
    for i, p in enumerate((shot, _back(shot))):
        with Image.open(p) as a:
            im.paste(a.convert("RGB").resize((CELL, CELL)), (i * CELL, 0))
    return im


def real(x) -> Path:
    """Where an indexed file is, refusing anything that has come to point outside its folder."""
    root = Path(db.one("SELECT path FROM folders WHERE id=?", x["folder_id"])["path"])
    p = (root / x["rel"]).resolve()
    if not _inside(p, root.resolve()) or SECRET.search(p.name) or not p.is_file():
        raise ValueError(f"Không đọc được {x['rel']}")
    return p


# ---- quét --------------------------------------------------------------------
def _walk(root: Path):
    n = 0
    for at, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith((".", "$")) and not SECRET.search(d) and not os.path.islink(os.path.join(at, d)))
        for name in names:
            kind = next((k for k, e in KINDS.items() if name.lower().endswith(e)), None)
            if not kind or SECRET.search(name):
                continue
            full = os.path.join(at, name)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if os.path.islink(full) or not 0 < st.st_size <= MOST[kind]:
                continue
            yield Path(full).relative_to(root).as_posix(), kind, st.st_size, st.st_mtime
            n += 1
            if n >= MAX_FILES:
                return


def _day(x) -> str:
    return time.strftime("%d/%m/%Y", time.localtime(x["mtime"]))


def _dir(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def _stem(rel: str) -> str:
    return rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]


def scan(fid):
    """Compare the folder with what is known: new and changed files wait to be looked at, vanished ones are forgotten."""
    f = db.one("SELECT * FROM folders WHERE id=?", fid)
    if not f:
        return
    root = Path(f["path"])
    if not root.is_dir():
        db.update("folders", fid, error="Không thấy thư mục này. Có thể ổ đĩa chưa cắm hoặc thư mục đã đổi chỗ", scanned=time.time())
        return
    found = {rel: (kind, size, at) for rel, kind, size, at in _walk(root)}
    stems = {(_dir(r), _stem(r).lower()) for r, x in found.items() if x[0] == "model"}
    best = {}  # cùng một mô hình thường nằm ở cả bản gốc lẫn trong game: giữ bản trong game
    for rel, (kind, size, _) in found.items():
        if kind == "model":
            score = (not re.search(r"(^|/)resources/", rel, re.I), not rel.lower().startswith("assets/"), len(rel))
            best[_stem(rel).lower()] = min(best.get(_stem(rel).lower(), (score, rel)), (score, rel))
    with LOCK:
        have = {x["rel"]: x for x in db.q("SELECT * FROM files WHERE folder_id=?", fid)}
        c = db.conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            for rel, (kind, size, at) in found.items():
                x = have.pop(rel, None)
                state = "new"
                if kind == "model":
                    top = best[_stem(rel).lower()][1]
                    game = top.lower().startswith("assets/")
                    state = "look" if top == rel or (rel.lower().startswith("assets/") and game and found[top][1] != size) else "skip"
                elif kind == "image" and ((_dir(rel), _stem(rel).lower()) in stems or TEXTURE.search(_stem(rel))):
                    state = "skip"  # ảnh bọc ngoài mô hình
                if not x:
                    db.insert("files", project_id=f["project_id"], folder_id=fid, rel=rel, kind=kind, size=size, mtime=at, state=state)
                elif x["size"] != size or abs(x["mtime"] - at) > 2:
                    db.update("files", x["id"], size=size, mtime=at, state="look" if x["state"] in ("done", "seen", "look", "error") and state != "skip" else state)
                elif kind == "model" and (x["state"] == "skip") != (state == "skip"):
                    db.update("files", x["id"], state=state)
            for x in have.values():
                db.run("DELETE FROM files WHERE id=?", x["id"])
                if x["kind"] == "model":
                    _drop(f["project_id"], x["id"])
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        db.update("folders", fid, scanned=time.time(), error="" if found else "Chưa thấy tài liệu, ảnh, clip hay mô hình nào trong thư mục này")


# ---- đọc chữ -----------------------------------------------------------------
def clean(t: str) -> str:
    t = REDACT[0].sub("[đã che khóa]", t)
    t = REDACT[1].sub("[đã che khóa]", t)
    return REDACT[2].sub(lambda m: m[1] + "[đã che]", t)


def _zipped(z, name) -> bytes:
    if z.getinfo(name).file_size > 60 << 20:
        raise ValueError("file quá lớn")
    return z.read(name)


def text(p: Path) -> str:
    """The words of a document, with anything that looks like a key covered."""
    ext = p.suffix.lower()
    try:
        if ext == ".pdf":
            import pypdf
            out = "\n".join(pg.extract_text() or "" for pg in pypdf.PdfReader(p).pages[:300])
        elif ext == ".docx":
            with zipfile.ZipFile(p) as z:
                w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
                out = "\n".join("".join(t.text or "" for t in par.iter(w + "t")) for par in ElementTree.fromstring(_zipped(z, "word/document.xml")).iter(w + "p"))
        elif ext == ".xlsx":
            with zipfile.ZipFile(p) as z:
                s, names = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}", z.namelist()
                words = ["".join(t.text or "" for t in si.iter(s + "t")) for si in ElementTree.fromstring(_zipped(z, "xl/sharedStrings.xml")).iter(s + "si")] if "xl/sharedStrings.xml" in names else []
                rows = []
                for n in sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))[:20]:
                    for r in ElementTree.fromstring(_zipped(z, n)).iter(s + "row"):
                        vals = [(words[int(v.text)] if c.get("t") == "s" else v.text or "") if (v := c.find(s + "v")) is not None else "".join(t.text or "" for t in c.iter(s + "t")) for c in r.iter(s + "c")]
                        rows.append(" | ".join(vals))
                out = "\n".join(rows)
        else:
            b = p.read_bytes()
            if b.startswith((b"\xff\xfe", b"\xfe\xff")):
                out = b.decode("utf-16", "replace")
            elif b"\0" in b[:4000]:
                raise ValueError("không phải file chữ")
            else:
                out = b.decode("utf-8-sig", "replace")
            if ext == ".csv":
                out = "\n".join(" | ".join(r) for r in csv.reader(io.StringIO(out)))
    except ImportError:
        raise ValueError("Chưa cài phần đọc PDF. Hãy chạy lại lệnh cài requirements.txt") from None
    except Exception as e:
        raise ValueError(f"Không đọc được {p.name}: {str(e)[:100] or type(e).__name__}") from None
    return clean(out)


def _plain(s: str) -> str:
    s = unicodedata.normalize("NFD", s.casefold().replace("đ", "d"))
    return "".join(c for c in s if not unicodedata.combining(c))


def _words(s: str) -> list[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)
    return [w for w in re.split(r"[\W_]+", _plain(s)) if len(w) > 1 or w.isdigit()]


TYPE = {"doc": "tài liệu", "code": "dữ liệu, mã", "image": "ảnh", "clip": "clip", "model": "mô hình 3D"}


def search(pid, q: str, kind: str = "", limit=30) -> list[dict]:
    """Files of a project whose name, description or words match."""
    want = list(dict.fromkeys(_words(q)))[:8]
    if not want:
        raise ValueError("Cần từ khóa để tìm")
    if kind and kind not in KINDS:
        raise ValueError("Loại file là doc, code, image, clip hoặc model")
    hits = []
    left = time.time() + 15
    for x in db.q("SELECT * FROM files WHERE project_id=?" + (" AND kind=?" if kind else "") + " AND NOT(kind='model' AND state='skip')", *([pid, kind] if kind else [pid])):
        head = " ".join(_words(f"{x['rel']} {x['name']} {x['what']}"))
        score, lines = 3 * sum(w in head for w in want), []
        if x["kind"] in ("doc", "code") and x["size"] < 400 << 10 and time.time() < left:
            try:
                for n, line in enumerate(text(real(x)).splitlines(), 1):
                    k = sum(w in _plain(line) for w in want)
                    if k and (k == len(want) or k > 1):
                        lines.append((k, n, line.strip()[:240]))
            except (ValueError, TypeError):
                pass
            if lines:
                lines = sorted(lines, key=lambda a: (-a[0], a[1]))[:4]
                score += lines[0][0] * 2
        if score:
            hits.append((score, x["use"], {"so": x["id"], "loai": TYPE[x["kind"]], "file": x["rel"], **({"ten": x["name"]} if x["name"] else {}), **({"la_gi": x["what"]} if x["what"] and x["state"] != "error" else {}),
                                           **({"dung_trong_video": f"m{x['id']}" if x["kind"] == "model" else str(x["asset_id"])} if x["kind"] == "model" and _shot(pid, x["id"]).exists() or x["asset_id"] else {}),
                                           **({"dong_khop": [f"{n}: {s}" for _, n, s in lines]} if lines else {})}))
    return [h[2] for h in sorted(hits, key=lambda h: (-h[0], -h[1]))[:limit]]


def read(pid, xid: int, start: int = 0) -> dict:
    x = db.one("SELECT * FROM files WHERE id=? AND project_id=?", xid, pid)
    if not x:
        raise ValueError("Không có file này trong các thư mục của dự án")
    if x["kind"] not in ("doc", "code"):
        return {"file": x["rel"], "loai": TYPE[x["kind"]], "ten": x["name"], "la_gi": x["what"]}
    t, start = text(real(x)), max(0, int(start))
    return {"file": x["rel"], "noi_dung": t[start:start + 14000], "tu_ky_tu": start, "tong_ky_tu": len(t), **({"doc_tiep_tu": start + 14000} if len(t) > start + 14000 else {})}


# ---- màu của mô hình trong Unity ---------------------------------------------------
_maps = {}


def _guids(root: Path, stamp) -> dict:
    """Unity names its pictures and materials by id; the id is in the .meta file beside each one."""
    if _maps.get("key") != (str(root), stamp):
        out = {}
        for at, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".")]
            for n in names:
                if n.lower().endswith((".mat.meta", ".png.meta", ".jpg.meta", ".jpeg.meta", ".tga.meta", ".webp.meta")):
                    try:
                        with open(os.path.join(at, n), encoding="utf-8", errors="replace") as h:
                            m = re.search(r"guid: (\w{32})", h.read(300))
                    except OSError:
                        continue
                    if m:
                        out[m[1]] = os.path.join(at, n[:-5])
        _maps.update(key=(str(root), stamp), map=out)
    return _maps["map"]


def _look_of(p: Path, root: Path, stamp) -> dict:
    """What colours a model: a picture of the same name beside it, or the materials its .meta file points to."""
    for end in ("", "_BaseColor", "_Albedo", "_BaseMap", "_Diffuse", "_basecolor", "_albedo"):
        for ext in (".png", ".jpg", ".jpeg", ".tga", ".webp"):
            if (t := p.with_name(p.stem + end + ext)).is_file():
                return {"tex": str(t), "mats": {}}
    mats, meta = {}, Path(str(p) + ".meta")
    if meta.is_file():
        ids = re.findall(r"type: UnityEngine:Material\s+(?:assembly:[^\n]*\n\s+)?name: ([^\n]+)\n\s+second: \{fileID: -?\d+, guid: (\w{32})", meta.read_text(encoding="utf-8", errors="replace"))
        where = _guids(root, stamp) if ids else {}
        for name, g in ids:
            m = where.get(g)
            if not m or not m.lower().endswith(".mat") or not os.path.isfile(m):
                continue
            y = Path(m).read_text(encoding="utf-8", errors="replace")
            tex = next((where[t[1]] for k in ("_BaseMap", "_MainTex", "_BaseColorMap") if (t := re.search(k + r":\s+m_Texture: \{fileID: \d+, guid: (\w{32})", y)) and t[1] in where), "")
            col = next((c for k in ("_BaseColor", "_Color") if (c := re.search(k + r": \{r: ([\d.e-]+), g: ([\d.e-]+), b: ([\d.e-]+)", y))), None)
            mats[name.strip().strip("'\"")] = {"tex": tex, "color": [min(1.0, float(v)) for v in col.groups()] if col else None}
    return {"tex": "", "mats": mats}


def _blender(job: dict, timeout: int):
    """One Blender start for many models. If a file makes Blender crash, go on with the ones after it."""
    todo, work = job["models"], db.DATA / "tam-blender"
    work.mkdir(exist_ok=True)
    spec, env = work / f"job-{threading.get_ident()}.json", {k: v for k, v in os.environ.items() if not k.startswith("YOUTOOL_")}
    done = lambda m: os.path.exists(m["out"]) or os.path.exists(m["out"] + ".err")
    try:
        for _ in range(len(todo)):
            spec.write_text(json.dumps({**job, "models": todo}), encoding="utf-8")
            try:
                subprocess.run(["blender", "-b", "--factory-startup", "--disable-autoexec", "-P", str(Path(__file__).with_name("blender_models.py")), "--", str(spec)], capture_output=True, timeout=timeout, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
            except subprocess.TimeoutExpired:
                pass
            except OSError:
                raise ValueError("Không mở được Blender") from None
            todo = [m for m in todo if not done(m)]
            if not todo:
                return
            Path(todo[0]["out"] + ".err").write_text("Blender dừng giữa chừng", encoding="utf-8")
            todo = todo[1:]
            if not todo:
                return
    finally:
        spec.unlink(missing_ok=True)


def _film(x) -> str:
    """The file name of this character's film version, when films use it."""
    f = db.loads(x.get("film"), {})
    return f["glb"] if f.get("on") and (db.DATA / "models" / f["glb"]).exists() else ""


def _spec(x, f, out) -> dict:
    if n := _film(x):  # bản đẹp không có dấu tóc, tay, tua: lấy theo bản của game, điểm nào gần nhất thì theo điểm đó
        game = x | {"film": "", "turn": (db.loads(x["film"], {}).get("game") or {}).get("turn", 0)}
        return {"file": str(db.DATA / "models" / n), "out": str(out), "tex": "", "mats": {}, "film": True, "like": _spec(game, f, "") | {"turn": game["turn"]}}
    p = real(x)
    return {"file": str(p), "out": str(out), **_look_of(p, Path(f["path"]), f["scanned"])}


def shoot(f, rows):
    """Take a picture of each model."""
    jobs = []
    for x in rows:
        out = _shot(x["project_id"], x["id"])
        _drop(x["project_id"], x["id"])
        db.update("files", x["id"], turn=0, rig="")
        try:
            jobs.append((x, _spec(x, f, out) | {"back": str(_back(out))}))
        except (ValueError, OSError) as e:
            db.update("files", x["id"], state="error", what=str(e)[:200])
    if jobs:
        _blender({"size": 320, "models": [s for _, s in jobs]}, 120 + 25 * len(jobs))
    for x, s in jobs:
        err = Path(s["out"] + ".err")
        if Path(s["out"]).exists():
            kw = {"state": "seen"}
        else:
            why = err.read_text(encoding="utf-8") if err.exists() else ""
            kw = {"state": "error", "what": "File này không có hình khối, có thể chỉ chứa chuyển động" if "no mesh" in why else f"Chưa mở được file này. {why}"[:200]}
        err.unlink(missing_ok=True)
        db.run("UPDATE files SET state=?" + (",what=?" if "what" in kw and not x["edited"] else "") + " WHERE id=?", kw["state"], *([kw["what"]] if "what" in kw and not x["edited"] else []), x["id"])


def sides_path(x, i) -> Path:
    return _shot(x["project_id"], x["id"]).with_name(f"{x['id']}-mat-{Path(n).stem if (n := _film(x)) else str(int(x['mtime'])) + '-' + str(x['size'])}-{int(i)}.jpg")


def sides_size(x) -> list[float] | None:
    f = sides_path(x, 0).with_suffix(".json")
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() and all(sides_path(x, i).exists() for i in range(4)) else None


def sides(x) -> tuple[list[Image.Image], list[float]]:
    """A model seen straight on from four sides, and its width, height and depth. Kept until the file changes."""
    if size := sides_size(x):
        got = []
        for i in range(4):
            with Image.open(sides_path(x, i)) as im:
                got.append(im.convert("RGB"))
        return got, size
    if not shutil.which("blender"):
        raise ValueError("Cần Blender để xem nhân vật của game")
    f, out = db.one("SELECT * FROM folders WHERE id=?", x["folder_id"]), db.DATA / "tam-blender" / f"rig-{x['id']}.json"
    out.parent.mkdir(exist_ok=True)
    pics, err = [Path(f"{out}.{i}.jpg") for i in range(4)], Path(str(out) + ".err")
    try:
        out.unlink(missing_ok=True)
        _blender({"do": "sides", "size": 1000, "models": [_spec(x, f, out)]}, 300)
        if not out.exists():
            raise ValueError(f"Không mở được mô hình {_stem(x['rel'])}: {err.read_text(encoding='utf-8')[:150] if err.exists() else ''}")
        got = []
        for p in pics:
            with Image.open(p) as im:
                got.append(im.convert("RGB"))
        size = json.loads(out.read_text(encoding="utf-8"))["size"]
        for old in sides_path(x, 0).parent.glob(f"{x['id']}-mat-*"):
            old.unlink(missing_ok=True)
        for i, im in enumerate(got):
            im.save(sides_path(x, i), quality=92)
        sides_path(x, 0).with_suffix(".json").write_text(json.dumps(size), encoding="utf-8")
        return got, size
    finally:
        for p in (out, err, *pics):
            p.unlink(missing_ok=True)


def portraits(x) -> list[bytes]:
    """Four large clean pictures of the game's own model, for sculpting its film version."""
    f, out = db.one("SELECT * FROM folders WHERE id=?", x["folder_id"]), db.DATA / "tam-blender" / f"chan-dung-{x['id']}.json"
    if not shutil.which("blender"):
        raise ValueError("Cần Blender để chụp nhân vật của game")
    out.parent.mkdir(exist_ok=True)
    pics, err = [Path(f"{out}.{i}.jpg") for i in range(4)], Path(str(out) + ".err")
    try:
        out.unlink(missing_ok=True)
        _blender({"do": "sides", "size": 1536, "clean": True, "models": [_spec(x | {"film": ""}, f, out)]}, 900)
        if not out.exists():
            raise ValueError(f"Không mở được mô hình {_stem(x['rel'])}: {err.read_text(encoding='utf-8')[:150] if err.exists() else ''}")
        return [_png(p) for p in pics]
    finally:
        for p in [*pics, out, err]:
            p.unlink(missing_ok=True)


def _png(p: Path) -> bytes:
    b = io.BytesIO()
    with Image.open(p) as im:
        im.convert("RGB").save(b, "PNG")
    return b.getvalue()


def _glb_path(x, rig) -> Path:
    if n := _film(x):
        return db.DATA / "models" / f"dien-{x['id']}-{Path(n).stem}-{x['turn']}{'-r2' if rig else ''}.glb"
    return db.DATA / "models" / f"game-{x['id']}-{int(x['mtime'])}-{x['size']}-{x['turn']}{'-r2' if rig else ''}.glb"


def glbs(pid, want) -> None:
    """Convert every model a film needs in one Blender start. What fails here is tried again, with its reason, by `glb`."""
    jobs = []
    for xid, rig in dict.fromkeys(want):
        x = db.one("SELECT * FROM files WHERE id=? AND project_id=? AND kind='model'", xid, pid)
        if x and not (out := _glb_path(x, rig)).exists():
            f, tmp = db.one("SELECT * FROM folders WHERE id=?", x["folder_id"]), out.with_suffix(".part.glb")
            tmp.unlink(missing_ok=True)
            try:
                jobs.append((_spec(x, f, tmp) | {"turn": x["turn"], "rig": rig}, tmp, out))
            except (ValueError, OSError):
                pass
    if len(jobs) < 2 or not shutil.which("blender"):
        return
    (db.DATA / "models").mkdir(parents=True, exist_ok=True)
    _blender({"do": "glb", "models": [j for j, _, _ in jobs]}, 900)
    for _, tmp, out in jobs:
        Path(str(tmp) + ".err").unlink(missing_ok=True)
        if tmp.exists():
            tmp.replace(out)


def glb(pid, xid, rig=False) -> Path:
    """A model of the game, ready for a 3D scene. Kept until the source changes. `rig` keeps the marks that say which part is tail, hair or arm."""
    x = db.one("SELECT * FROM files WHERE id=? AND project_id=? AND kind='model'", xid, pid)
    if not x:
        raise ValueError(f"Dự án không có mô hình m{xid}")
    out = _glb_path(x, rig)
    if not out.exists():
        if not shutil.which("blender"):
            raise ValueError("Cần Blender để đưa mô hình của game vào video")
        out.parent.mkdir(parents=True, exist_ok=True)
        f = db.one("SELECT * FROM folders WHERE id=?", x["folder_id"])
        tmp = out.with_suffix(".part.glb")
        tmp.unlink(missing_ok=True)
        _blender({"do": "glb", "models": [_spec(x, f, tmp) | {"turn": x["turn"], "rig": rig}]}, 900)
        err = Path(str(tmp) + ".err")
        if not tmp.exists():
            why = err.read_text(encoding="utf-8") if err.exists() else ""
            err.unlink(missing_ok=True)
            raise ValueError(f"Không chuyển được mô hình {_stem(x['rel'])}: {why[:150]}")
        tmp.replace(out)
    return out


# ---- AI xem ------------------------------------------------------------------
def _brain() -> bool:
    return config.get("ai_provider") not in ("none", "mcp", "demo")


CAST = 12  # biết chừng này nhân vật thì đủ người đóng phim


def _casting(pid) -> bool:
    """Characters come first: without them there is no film. Ends when enough are known or the best models have all been looked at."""
    n = db.one("SELECT SUM(role='character') c, SUM(state='done') d FROM files WHERE project_id=? AND kind='model'", pid)
    return (n["c"] or 0) < CAST and (n["d"] or 0) < 240


def room(pid=None) -> bool:
    """Reading files may use at most half of a day's limit on API keys, so videos and chat still have theirs. A project still looking for its characters gets a little more."""
    if ai.on_plan():
        return not ai.blocked() and (ai.spare() or bool(pid) and _casting(pid))
    u, share = ai.paid(), .8 if pid and _casting(pid) else .5
    return u["n"] < int(config.get("cap_ai_calls") * share) and u["usd"] < config.get("cap_ai_usd") * share


def _sheet(cells: list[tuple[int, Image.Image]], out: Path, cols=COLS, size=(CELL, CELL)):
    w, h = size
    im = Image.new("RGB", (cols * w, -(-len(cells) // cols) * h), "#20242c")
    d, font = ImageDraw.Draw(im), ImageFont.load_default(20)
    for i, (n, pic) in enumerate(cells):
        x, y = i % cols * w, i // cols * h
        pic = ImageOps.contain(pic.convert("RGB"), (w - 4, h - 4))
        im.paste(pic, (x + (w - pic.width) // 2, y + (h - pic.height) // 2))
        box = d.textbbox((x + 4, y + 3), str(n), font=font)
        d.rectangle((box[0] - 3, box[1] - 3, box[2] + 3, box[3] + 3), fill="black")
        d.text((x + 4, y + 3), str(n), fill="white", font=font)
    im.save(out, quality=88)


def _about(pid, n=14000) -> str:
    p, out = project.get(pid), []
    for k in db.q("SELECT title,text FROM notes WHERE project_id=? ORDER BY source!='user',id", pid):
        if n > 0:
            out.append({"ten": k["title"], "noi_dung": k["text"][:min(n, 2500)]})
            n -= len(out[-1]["noi_dung"])
    return engine.data({"san_pham": p["name"], "mo_ta": p["brief"], "kien_thuc": out})


def _ask_pictures(pid, groups, want, note, shape=SeenAll) -> dict:
    """Show numbered sheets to the AI. groups: lists of (number, picture, words about it)."""
    tmp = db.DATA / "tam-anh"
    tmp.mkdir(exist_ok=True)
    files, words = [], []
    try:
        for i, (cells, kw) in enumerate(groups):
            files.append(tmp / f"{threading.get_ident()}-{i}.jpg")
            _sheet([(n, pic) for n, pic, _ in cells], files[-1], **kw)
            words += [f"{n}: {w}" for n, _, w in cells]
        r = ai.ask(shape, engine.RULES, want + "\nTrả về đủ mọi số, mỗi số một mục. Chỉ tả điều nhìn thấy hoặc có trong dữ liệu; không chắc thì nói chung chung, đừng đoán tên.\n"
                   + _about(pid) + "\nTên file theo số:\n" + engine.data("\n".join(words)), note, files)
    finally:
        for f in files:
            f.unlink(missing_ok=True)
    return {s.n: s for s in r.items}


def _choose(f) -> bool:
    """Decide what in a new folder is worth reading. Names and counts go to the AI, nothing else."""
    fid, known = f["id"], db.loads(f["settings"], {})
    new = db.q("SELECT id,rel,kind,size,mtime FROM files WHERE folder_id=? AND state='new' ORDER BY rel", fid)
    if not new:
        return False
    put = lambda ids, state: [db.update("files", i, state=state) for i in ids]
    dirs = known.get("dirs", {})
    if known:  # đã chọn một lần: file mới trong thư mục quen theo lựa chọn cũ, tài liệu và clip mới thì xem luôn
        rest = []
        for x in new:
            if x["kind"] == "image" and _dir(x["rel"]) not in dirs:
                rest.append(x)
            else:
                put([x["id"]], "look" if x["kind"] in ("doc", "clip") or x["kind"] == "image" and dirs[_dir(x["rel"])] else "skip")
        new = rest
        if not new:
            return True
    if not _brain() or not room(f["project_id"]):
        return False
    by = {k: [x for x in new if x["kind"] == k][:n] for k, n in (("doc", 300), ("code", 900), ("clip", 300))}
    pics, mods = {}, {}
    for x in new:
        if x["kind"] == "image":
            pics.setdefault(_dir(x["rel"]), []).append(x)
    for x in db.q("SELECT rel FROM files WHERE folder_id=? AND kind='model' AND state!='skip' ORDER BY rel", fid):
        mods.setdefault(_dir(x["rel"]), []).append(x)
    eg = lambda xs: ", ".join(_stem(x["rel"]) for x in xs[::max(1, len(xs) // 6)][:6])
    pd, md = list(pics)[:400], list(mods)[:200]
    lst = lambda xs: [f"{x['id']}: {x['rel']} ({x['size'] // 1024 + 1} KB, sửa {_day(x)})" for x in xs]
    r = ai.ask(Pick, engine.RULES, "Chủ kênh cho bạn đọc thư mục của sản phẩm trên máy họ. Từ danh sách tên file, chọn thứ giúp bạn hiểu sản phẩm và làm video về nó:\n"
               "- docs: tài liệu về cách chơi, nhân vật, câu chuyện, tính năng, tối đa 30. Bỏ số liệu đo, file dịch, hướng dẫn kỹ thuật, tài liệu của gói bên thứ ba.\n"
               "- code: tối đa 8 file có vẻ chứa bảng tên, lời giới thiệu nhân vật, vật phẩm, màn chơi. Bỏ mã xử lý thông thường.\n"
               "- image_dirs: thư mục có ảnh chụp màn hình, tranh, biểu tượng, logo đem đi giới thiệu được, tối đa 25. Bỏ ảnh bọc mô hình, mảnh giao diện rời, ảnh thử nghiệm.\n"
               "- clips: clip quay trong game hoặc giới thiệu, tối đa 40.\n- model_dirs: xếp mọi thư mục mô hình, nhân vật và con vật trước, mảnh ghép kiến trúc sau.\n"
               + engine.data({"san_pham": project.get(f["project_id"])["name"], "tai_lieu": lst(by["doc"]), "du_lieu_va_ma": lst(by["code"]), "clip": lst(by["clip"]),
                              "thu_muc_anh": [f"{i}: {d or '.'} ({len(pics[d])} ảnh, ví dụ {eg(pics[d])})" for i, d in enumerate(pd)],
                              "thu_muc_mo_hinh": [f"{i}: {d or '.'} ({len(mods[d])} mô hình, ví dụ {eg(mods[d])})" for i, d in enumerate(md)]}), "chọn file để đọc")
    look = set(r.docs[:30]) | set(r.code[:8]) | set(r.clips[:40])
    good = {pd[i] for i in r.image_dirs[:25] if 0 <= i < len(pd)}
    for d, xs in pics.items():
        if d in good:
            keep = sorted(xs, key=lambda x: -x["size"])[:24]
            look |= {x["id"] for x in keep}
    put([x["id"] for x in new if x["id"] in look], "look")
    put([x["id"] for x in new if x["id"] not in look], "skip")
    for n, i in enumerate(r.model_dirs):
        if 0 <= i < len(md):
            for x in db.q("SELECT id,rel FROM files WHERE folder_id=? AND kind='model'", fid):
                if _dir(x["rel"]) == md[i]:
                    db.update("files", x["id"], rank=n + 1)
    db.update("folders", fid, settings=json.dumps({"dirs": {**dirs, **{d: d in good for d in pics}}}, ensure_ascii=False))
    return True


def _docs(f) -> bool:
    from . import phases
    batch, size, pid = [], 0, f["project_id"]
    for x in db.q("SELECT * FROM files WHERE folder_id=? AND state='look' AND kind IN('doc','code') ORDER BY kind DESC,rel", f["id"]):
        note = x["note_id"] and db.one("SELECT source FROM notes WHERE id=?", x["note_id"])
        if x["note_id"] and (not note or note["source"] != "file"):  # chủ kênh đã sửa hoặc xóa ghi chú này
            db.update("files", x["id"], state="done")
            continue
        try:
            t = text(real(x)).strip()
        except ValueError as e:
            db.update("files", x["id"], state="error", what=str(e)[:200])
            continue
        if not t:
            db.update("files", x["id"], state="done")
            continue
        if batch and size + len(t) > 70000:
            break
        batch.append((x, t[:80000]))
        size += len(t)
    if not batch:
        return False
    r = ai.ask(DocNotes, engine.RULES, "Đọc các file dưới đây của chủ kênh và ghi lại điều cần biết để làm video về sản phẩm: cách chơi, nhân vật và vật phẩm (tên đúng như trong file, kèm tên file mô hình nếu có), "
               "câu chuyện, điểm hấp dẫn, từ dùng trong game. Mỗi file một ghi chú. Các file trái nhau thì file mới hơn, hoặc file tự ghi là bản hiện hành, mới đúng; ghi chú của file cũ phải mở đầu bằng 'Bản cũ:' và chỉ nêu điều còn đúng. Tách rõ điều ĐÃ CÓ trong sản phẩm với điều MỚI DỰ ĐỊNH hoặc chưa rõ. "
               "Không chép số liệu kinh doanh, lương, khóa, địa chỉ máy chủ hay thông tin cá nhân.\n"
               + engine.data([{"file": x["id"], "ten": x["rel"], "ngay_sua": _day(x), "noi_dung": t} for x, t in batch]), "đọc tài liệu")
    got = {n.file: clean(n.text).strip() for n in r.notes}
    for x, _ in batch:
        t, nid = got.get(x["id"], ""), x["note_id"]
        if t:
            try:
                nid = phases.save_note(pid, f"Tài liệu: {x['rel'].rsplit('/', 1)[-1]} ({_day(x)})", t[:phases.NOTE], nid, "file")
            except ValueError as e:  # đã đủ số ghi chú
                db.log(f"Không lưu thêm được ghi chú từ tài liệu: {e}", "warn")
        db.update("files", x["id"], state="done", note_id=nid, what=t.split("\n")[0][:300])
    return True


def _take(x, s: Seen):
    """Copy a good picture or clip into the project, so a change in the game folder can't break a video."""
    pid, src = x["project_id"], real(x)
    old = x["asset_id"] and db.one("SELECT * FROM assets WHERE id=?", x["asset_id"])
    if x["asset_id"] and not old:
        return  # chủ kênh đã xóa nó khỏi dự án
    if not old:
        logo = s.logo and x["kind"] == "image" and not db.one("SELECT 1 FROM assets WHERE project_id=? AND kind='logo'", pid)
        most = {"image": 60, "clip": 30}[x["kind"]]
        if not logo and (s.use < 3 or db.one("SELECT COUNT(*) n FROM files WHERE project_id=? AND kind=? AND asset_id IS NOT NULL", pid, x["kind"])["n"] >= most):
            return
    else:
        logo = False
    tmp = project.folder(pid) / f"tai-{x['id']}-{threading.get_ident()}"
    try:
        shutil.copyfile(src, tmp)
        aid = project.add_file(pid, tmp, src.name, logo, f"{s.name}. {s.what}"[:500])
    finally:
        for t in tmp.parent.glob(tmp.name + "*"):
            t.unlink(missing_ok=True)
    if old:  # giữ nguyên số tư liệu, vì kịch bản đã viết nhắc tới số đó
        new = project.asset(pid, aid)
        db.update("assets", old["id"], **{k: new[k] for k in ("file", "width", "height", "duration")})
        db.run("DELETE FROM assets WHERE id=?", aid)
        (db.DATA / old["file"]).unlink(missing_ok=True)
        (project.folder(pid) / f"{old['id']}-nho.jpg").unlink(missing_ok=True)
    else:
        db.update("files", x["id"], asset_id=aid)


def _frames(p: Path, dur: float) -> Image.Image:
    tmp, out = db.DATA / "tam-anh", Image.new("RGB", (3 * 250, 250), "#20242c")
    tmp.mkdir(exist_ok=True)
    f = tmp / f"khung-{threading.get_ident()}.jpg"
    for i, at in enumerate((.15, .5, .85)):
        media.ff("-ss", round(dur * at, 2), "-i", p, "-frames:v", 1, "-vf", "scale=500:-2", f)
        with Image.open(f) as im:
            im = ImageOps.contain(im.convert("RGB"), (246, 246))
        out.paste(im, (i * 250 + (250 - im.width) // 2, (250 - im.height) // 2))
        f.unlink()
    return out


def _media(f) -> bool:
    for kind, most in (("image", SHEET), ("clip", 12)):
        cells, rows = [], {}
        for x in db.q("SELECT * FROM files WHERE folder_id=? AND state='look' AND kind=? ORDER BY rel LIMIT ?", f["id"], kind, most):
            try:
                p = real(x)
                if kind == "image":
                    with Image.open(p) as im:
                        if min(im.size) < 200 or max(im.size) < 400:
                            db.update("files", x["id"], state="skip")
                            continue
                        size = im.size
                        im.draft("RGB", (600, 600))
                        pic = ImageOps.contain(im.convert("RGBA"), (300, 300))
                        back = Image.new("RGBA", pic.size, "#8a8f98")
                        pic = Image.alpha_composite(back, pic)
                    cells.append((x["id"], pic, f"{x['rel']} ({size[0]}x{size[1]})"))
                else:
                    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)], capture_output=True, text=True, timeout=60).stdout.strip())
                    if dur < 2:
                        raise ValueError("clip quá ngắn")
                    cells.append((x["id"], _frames(p, dur), f"{x['rel']} ({dur:.0f} giây)"))
                rows[x["id"]] = x
            except (ValueError, OSError, media.RenderError, subprocess.SubprocessError, Image.DecompressionBombError) as e:
                db.update("files", x["id"], state="error", what=f"Không mở được. {str(e)[:120]}")
        if not cells:
            continue
        got = _ask_pictures(f["project_id"], [(cells, {"cols": 6, "size": (250, 250)} if kind == "image" else {"cols": 2, "size": (750, 250)})],
                            ("Mỗi ô là một ảnh lấy từ thư mục của sản phẩm." if kind == "image" else "Mỗi ô là ba khung hình của một clip, theo thứ tự thời gian.")
                            + " So với kiến thức dự án: hình là của sản phẩm khác hoặc trò chơi khác thì nói rõ trong what và use là 0. Nói rõ đó là hình chụp thật trong game, tranh ý tưởng, hay hình thử nghiệm. use từ 3 trở lên chỉ dành cho hình đẹp, rõ, cho người xem thấy sản phẩm thật; hình thử nghiệm, có lưới đo, có chữ gỡ lỗi hoặc mảnh giao diện rời thì 0-1.", "xem ảnh" if kind == "image" else "xem clip")
        for i, x in rows.items():
            s = got.get(i)
            if s:
                try:
                    _take(x, s)
                except (ValueError, OSError) as e:
                    db.log(f"Không lấy được {x['rel']}: {e}", "warn")
            db.update("files", i, state="done", **({"name": s.name[:100], "what": s.what[:400], "use": s.use} if s else {}))
        return True
    return False


def _models(f) -> bool:
    ready = db.q("SELECT * FROM files WHERE folder_id=? AND kind='model' AND state='seen' ORDER BY rank=0,rank,rel LIMIT ?", f["id"], SHEET * 2)
    wait = db.q("SELECT * FROM files WHERE folder_id=? AND kind='model' AND state='look' ORDER BY rank=0,rank,rel LIMIT ?", f["id"], SHEET) if shutil.which("blender") else []
    best = lambda x: (x["rank"] == 0, x["rank"])
    if wait and (len(ready) < SHEET * 2 or best(wait[0]) < best(ready[-1]) or not _brain() or not room(f["project_id"])):
        shoot(f, wait)
        return True
    if not ready or not _brain() or not room(f["project_id"]):
        return False
    cells = []
    for x in ready:
        try:
            cells.append((x["id"], _pair(_shot(x["project_id"], x["id"])), x["rel"]))
        except OSError:
            db.update("files", x["id"], state="look")
    if not cells:
        return True
    got = _ask_pictures(f["project_id"], [(cells[i:i + 20], {"cols": 4, "size": (CELL * 2, CELL)}) for i in range(0, len(cells), 20)],
                        "Mỗi ô là hai hình chụp của cùng một mô hình 3D trong game, từ hai phía đối nhau, nền xám và màu có thể thiếu. Cho biết mô hình đó là gì, dựa vào hình, tên file và kiến thức dự án. "
                        "name là tên gọi trong game nếu kiến thức có, không thì gọi bằng tiếng Việt. use 4-5 cho nhân vật, con vật, vật nổi bật; 0-1 cho mảnh ghép tường, cột, sàn. logo luôn là false.", "nhận ra mô hình 3D", SeenModels)
    for n, _, _ in cells:
        s = got.get(n)
        db.update("files", n, state="done")
        if s:
            db.run("UPDATE files SET role=? WHERE id=? AND (edited=0 OR role='')", s.role, n)  # chủ kênh đã nói là nhân vật thì giữ
            db.run("UPDATE files SET name=?,what=?,use=? WHERE id=? AND edited=0", s.name[:100], s.what[:400], s.use, n)  # tên chủ kênh tự đặt thì giữ
        shot = _shot(f["project_id"], n)
        if s and s.right and _back(shot).exists():  # từ đây hình chính là mặt trước, và model được xoay lại khi vào cảnh
            _back(shot).replace(shot)
            db.update("files", n, turn=180)
        _back(shot).unlink(missing_ok=True)
    return True


def step(f) -> bool:
    """One piece of work for a folder. False when nothing can be done now."""
    if _choose(f):
        return True
    smart = _brain() and room(f["project_id"])
    known = db.one("SELECT 1 FROM files WHERE project_id=? AND kind='model' AND role='character'", f["project_id"])
    if not known and _casting(f["project_id"]) and _models(f):  # chưa có nhân vật thì chưa làm phim được, nên tìm trước cả tài liệu
        return True
    if smart and _docs(f) or _casting(f["project_id"]) and _models(f):
        return True
    return smart and _media(f) or _models(f)


def look(fid):
    """Keep going, but let other due work in between."""
    until = time.time() + 600
    while (f := db.one("SELECT f.* FROM folders f JOIN projects p ON p.id=f.project_id WHERE f.id=? AND p.status!='closed'", fid)) and not config.get("paused") and step(f):
        if time.time() > until or db.one("SELECT 1 FROM jobs WHERE status='queued' AND run_at<=? AND kind NOT IN('comic','render')", time.time()):
            return


def _todo(fid) -> bool:
    """Whether there is something `look` can do right now."""
    n = {(r["kind"], r["state"]): r["n"] for r in db.q("SELECT kind,state,COUNT(*) n FROM files WHERE folder_id=? AND state IN('new','look','seen') GROUP BY kind,state", fid)}
    smart = _brain() and room(db.one("SELECT project_id FROM folders WHERE id=?", fid)["project_id"])
    return any((s == "look" and shutil.which("blender") is not None or s == "seen" and smart) if k == "model" else smart for k, s in n)


def tick():
    """Look for new files twice an hour, and go on with whatever is waiting."""
    now = time.time()
    for f in db.q("SELECT f.* FROM folders f JOIN projects p ON p.id=f.project_id WHERE p.status!='closed'"):
        if db.one("SELECT 1 FROM jobs WHERE kind IN('folder_scan','folder_look') AND ref=? AND (status IN('queued','running') OR status='failed' AND updated>?)", f["id"], now - 6 * 3600):
            continue
        if (f["scanned"] or 0) < now - 1800:
            db.enqueue("folder_scan", f["id"])
        elif _todo(f["id"]):
            db.enqueue("folder_look", f["id"])


# ---- cho kịch bản và trang quản lý -------------------------------------------------
def models_for(pid, about: str = "", limit=40) -> list[dict]:
    """The models worth knowing for this subject: the matching ones first, then the most striking."""
    rows = db.q("SELECT id,rel,name,what,use FROM files WHERE project_id=? AND kind='model' AND state IN('seen','done') AND (what!='' OR name!='')", pid)
    want = set(w for w in _words(about) if len(w) > 2)
    hit = lambda x: len(want & set(_words(f"{x['rel'].rsplit('/', 1)[-1]} {x['name']} {x['what']}"))) if want else 0
    return [{"so": f"m{x['id']}", "ten": x["name"] or _stem(x["rel"]), "la_gi": x["what"][:160]} for x in sorted(rows, key=lambda x: -(hit(x) + x["use"] * 1.5))[:limit] if x["use"] > 1 or hit(x) > 1]


def has_model(pid, xid) -> bool:
    return bool(db.one("SELECT 1 FROM files WHERE id=? AND project_id=? AND kind='model' AND state IN('seen','done')", xid, pid))


def outline(pid) -> list[dict]:
    """What the AI is told about the linked folders besides the notes."""
    return [{"thu_muc": f["path"], "co": {TYPE[r["kind"]]: r["n"] for r in db.q("SELECT kind,COUNT(*) n FROM files WHERE folder_id=? AND NOT(kind='model' AND state='skip') GROUP BY kind", f["id"])}}
            for f in db.q("SELECT id,path FROM folders WHERE project_id=? ORDER BY id", pid)]


def public(pid) -> list[dict]:
    out = []
    for f in db.q("SELECT id,path,error,scanned FROM folders WHERE project_id=? ORDER BY id", pid):
        n = {}
        for r in db.q("SELECT kind,state,COUNT(*) n FROM files WHERE folder_id=? GROUP BY kind,state", f["id"]):
            n.setdefault(r["kind"], {})[r["state"]] = r["n"]
        m = n.get("model", {})
        f["models"], f["named"], f["shot"] = sum(v for k, v in m.items() if k != "skip"), m.get("done", 0), m.get("done", 0) + m.get("seen", 0)
        f["bad"] = sum(s.get("error", 0) for s in n.values())
        f["read"] = sum(n.get(k, {}).get("done", 0) for k in ("doc", "code"))
        f["taken"] = db.one("SELECT COUNT(*) n FROM files f JOIN assets a ON a.id=f.asset_id WHERE folder_id=?", f["id"])["n"]
        rest = sum(v for s in n.values() for k, v in s.items() if k in ("new", "look", "seen"))
        j = db.one("SELECT kind,status,error FROM jobs WHERE ref=? AND kind IN('folder_scan','folder_look') AND status!='done' ORDER BY id DESC", f["id"])
        f["busy"] = bool(j and j["status"] == "running")
        waits = {k for k, s in n.items() if any(s.get(x) for x in ("new", "look", "seen"))}
        f["now"] = ("" if f["error"] else "Đang chờ vì YouTool tạm dừng" if config.get("paused") and (rest or not f["scanned"]) else "Đang quét thư mục" if not f["scanned"] or j and j["kind"] == "folder_scan" and f["busy"]
                    else f"Chưa đọc tiếp được: {j['error'][:150]}" if j and j["status"] == "failed" else "Đã đọc xong, tự xem lại khi có file mới" if not rest
                    else "Cần chọn bộ não AI để đọc tiếp" if not _brain() and not (m.get("look") and shutil.which("blender")) else "Cần cài Blender để xem mô hình 3D" if waits == {"model"} and m.get("look") and not m.get("seen") and not shutil.which("blender")
                    else (f"{(ai.blocked() or ['Gói sắp hết lượt'])[0]}, sẽ tự đọc tiếp khi gói mở lại" if ai.on_plan() else "Đã dùng hết phần hạn mức API key dành cho việc đọc file hôm nay, mai đọc tiếp") if _brain() and not room(pid) and not m.get("look") else "Đang đọc")
        del f["scanned"]
        out.append(f)
    return out


def models(pid, q: str = "", page: int = 0, per=48) -> dict:
    """One page of the model gallery."""
    want = _words(q)
    rows = [x for x in db.q("SELECT id,rel,name,what,use,state,mtime,turn FROM files WHERE project_id=? AND kind='model' AND state IN('seen','done','error') ORDER BY state='error',use DESC,rank=0,rank,rel", pid)
            if not want or all(w in " ".join(_words(f"{x['rel']} {x['name']} {x['what']}")) for w in want)]
    return {"total": len(rows), "page": page, "pages": -(-len(rows) // per), "items": [{k: x[k] for k in ("id", "rel", "name", "what", "state")} | {"v": int(x["mtime"]) + x["turn"], "shot": _shot(pid, x["id"]).exists()} for x in rows[page * per:(page + 1) * per]]}


def rename(pid, xid, name: str, what: str):
    if not db.run("UPDATE files SET name=?,what=?,edited=1,use=MAX(use,3) WHERE id=? AND project_id=? AND kind='model'", name.strip()[:100], what.strip()[:400], xid, pid):
        raise ValueError("Không có mô hình này")


def sweep():
    for d in ("tam-anh", "tam-blender"):
        for f in (db.DATA / d).glob("*"):
            if f.stat().st_mtime < time.time() - 86400:
                f.unlink(missing_ok=True)
