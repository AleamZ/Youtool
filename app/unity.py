"""3D shots rendered by the Unity Editor on this computer, in a project of YouTool's own. Only fixed code runs; scripts give data."""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import config, db

HERE = Path(__file__).with_name("unity")
LOCK = threading.Lock()  # một project chỉ mở được bằng một Unity
PAUSE = 20
RETRY = 1800  # giây chờ sau một lần lỗi trước khi thử lại, để một video không đợi Unity nhiều lần
BLOCKED = 600  # bị chặn từ bên ngoài (giấy phép, project đang mở) thì hỏi lại sớm hơn
LICENSE = "Unity chưa có giấy phép."
OPEN = "Project dựng hình của YouTool đang mở"
START = "Unity khởi động chậm vì máy đang bận"
last = {"error": "", "at": 0.0}


class UnityError(Exception):
    pass


def _key(p: str) -> tuple:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)[abfp](\d+)", p)
    return tuple(map(int, m.groups())) if m else (0,)


def find() -> str:
    """The newest installed Unity Editor, or ''."""
    if p := os.environ.get("YOUTOOL_UNITY"):
        return p if Path(p).exists() else ""
    if os.name == "nt":
        roots = [os.path.expandvars(r"%ProgramFiles%\Unity\Hub\Editor")]
        try:
            roots.append(json.loads(Path(os.path.expandvars(r"%APPDATA%\UnityHub\secondaryInstallPath.json")).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        exe = r"*\Editor\Unity.exe"
    else:
        roots, exe = [str(Path.home() / "Unity/Hub/Editor"), "/opt/unity/editors"], "*/Editor/Unity"
    found = [p for r in roots if r and isinstance(r, str) for p in glob.glob(os.path.join(glob.escape(r), exe)) if _key(p) >= (2021, 3)]
    return max(found, key=_key, default="")


def version(exe: str) -> str:
    return ".".join(map(str, k[:3])) + f"f{k[3]}" if len(k := _key(exe)) == 4 else "unity"


def stage() -> bool:
    """Whether characters can act here. Only Unity can film them, so choosing Blender for plain 3D scenes does not switch story films off."""
    return bool(config.get("use_blender") and not config.get("render_node_url") and find())


def chosen() -> bool:
    """Whether plain 3D scenes should go through Unity right now."""
    return stage() and config.get("engine_3d") != "blender"


def stamp() -> str:
    """Changes with the code that draws the pictures, so an improved look is never served from old clips."""
    return hashlib.sha256(b"".join(f.read_bytes() for d in ("Editor", "Shaders") for f in sorted((HERE / d).iterdir()))).hexdigest()[:10]


def _project(exe: str) -> Path:
    """One small project per Unity version, refreshed from the files shipped with YouTool."""
    root = db.DATA / "unity" / version(exe)
    ours = [(f, root / "Assets" / f.relative_to(HERE)) for d in ("Editor", "Shaders") for f in sorted((HERE / d).iterdir())]
    for src, dst in [*ours, (HERE / "manifest.json", root / "Packages/manifest.json")]:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists() or dst.name != "manifest.json" and dst.read_bytes() != src.read_bytes():  # Unity tự ghi thêm vào manifest
            shutil.copyfile(src, dst)
    v = root / "ProjectSettings/ProjectVersion.txt"
    if not v.exists():  # thiếu file này Unity coi là project cũ và tải thêm hàng chục gói, lần đầu mất hơn 20 phút
        v.parent.mkdir(exist_ok=True)
        v.write_text(f"m_EditorVersion: {version(exe)}\n", encoding="utf-8")
    return root


def explain(log: str) -> str:
    low = log.lower()
    if "no valid unity editor license" in low or "no ulf license" in low or "license is not valid" in low or "com.unity.editor.headless" in low and "not found" in low:
        return LICENSE + " Hãy mở Unity Hub, đăng nhập, kích hoạt gói Personal rồi để Hub mở. Đang chạy một bản Unity khác thì hãy đóng nó."
    if "another unity instance is running with this project" in low or "multiple unity instances" in low:
        return OPEN + " trong một cửa sổ Unity khác"
    if "could not connect to ipc stream" in low or "unity package manager local server" in low:
        return START
    if "no graphics device" in low:
        return "Unity không dùng được card đồ họa"
    m = re.search(r"YOUTOOL FAIL ([^\n]+)", log) or re.search(r"([^\n]*error CS\d+[^\n]*)", log)
    return m[1].strip()[:300] if m else "Unity dừng giữa chừng. Xem data/unity/log.txt"


def blocked(error: str) -> bool:
    """Something outside the video is in the way, so trying again later is enough and the video is not at fault."""
    return error.startswith((LICENSE, OPEN, START))


def _wait(e: UnityError, seconds: float) -> UnityError:
    e.wait = seconds  # engine.execute đợi chừng này rồi chạy lại
    return e


def render(clips: list[dict], timeout: int = 2400) -> None:
    """Render all the given clips in one Unity start. Each clip names an empty folder that receives f_0001.jpg and so on."""
    exe = find()
    if not exe:
        raise UnityError("Chưa cài Unity")
    rest = last["at"] + (BLOCKED if blocked(last["error"]) else RETRY) - time.time()
    if last["error"] and rest > 0:  # chưa mở Unity nên việc này chỉ đợi, không tính là một lần hỏng
        raise _wait(UnityError(last["error"]), rest + 5)
    with LOCK:
        try:
            _run(exe, clips, timeout)
            last.update(error="", at=0.0)
        except UnityError as e:
            last.update(error=str(e), at=time.time())
            if blocked(str(e)):
                _wait(e, BLOCKED + 5)
            raise


def _run(exe, clips, timeout):
    root, log = _project(exe), db.DATA / "unity" / "log.txt"
    spec = root / "job.json"
    for c in clips:
        shutil.rmtree(c["folder"], ignore_errors=True)
    spec.write_text(json.dumps({"clips": clips}), encoding="utf-8")
    cmd = [exe, "-batchmode", "-projectPath", str(root), "-executeMethod", "YouToolRender.Run", "-logFile", str(log), "-ytspec", str(spec)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("YOUTOOL_")}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)  # nhường máy cho chủ kênh
    for _ in range(3):  # lần đầu Unity có thể cần chạy lại sau khi đổi hệ màu
        log.unlink(missing_ok=True)
        try:
            p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, env=env, creationflags=flags)
        except subprocess.TimeoutExpired:
            raise UnityError(f"Unity chạy quá {timeout // 60} phút") from None
        except OSError as e:
            raise UnityError(f"Không mở được Unity: {type(e).__name__}") from None
        if p.returncode and log.exists() and explain(log.read_text(encoding="utf-8", errors="replace")) == START:
            time.sleep(PAUSE)  # máy đang bận, mở lại là được
        elif p.returncode != 10:
            break
    bad = [c for c in clips if len(list(Path(c["folder"]).glob("f_*.jpg"))) != c["frames"]]
    if p.returncode or bad:
        raise UnityError(explain(log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""))
