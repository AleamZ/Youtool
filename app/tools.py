"""What the computer running YouTool has, and one-click installs of it. Only the fixed commands below can ever run."""
import json
import base64
import glob
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import accounts, ai, config, db, media, studio, unity
from .youtube import YTError

WINDOWS = os.name == "nt"
PACKAGES = {"ffmpeg": "Gyan.FFmpeg", "chrome": "Google.Chrome", "blender": "BlenderFoundation.Blender", "unity": "Unity.UnityHub"}  # mã gói trong winget
state = {"tool": "", "error": "", "unity": ""}


def refresh_path() -> None:
    """A program installed while YouTool runs is not in this process's PATH yet; read the current one from Windows."""
    if not WINDOWS:
        return
    import winreg
    dirs = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"), (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                dirs += os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]).split(";")
        except OSError:
            pass
    dirs.append(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links"))
    dirs += sorted(glob.glob(os.path.expandvars(r"%ProgramFiles%\Blender Foundation\Blender *")), reverse=True)  # bộ cài Blender không tự thêm vào PATH
    have = os.environ.get("PATH", "").split(";")
    seen = {d.rstrip("\\").lower() for d in have}
    os.environ["PATH"] = ";".join(have + [d for d in dirs if d and d.rstrip("\\").lower() not in seen])


def have() -> dict:
    try:
        chrome = bool(studio.find_chrome())
    except YTError:
        chrome = False
    return {"ffmpeg": bool(shutil.which("ffmpeg") and shutil.which("ffprobe")), "chrome": chrome, "blender": bool(shutil.which("blender")), "unity": bool(unity.find()), "unityhub": WINDOWS and (Path(os.path.expandvars(r"%ProgramFiles%\Unity Hub\Unity Hub.exe")).exists() or any(Path(os.path.expandvars(r"%LOCALAPPDATA%\Packages")).glob("*Unity*Hub*")))}


def install(tool: str) -> None:
    if tool not in PACKAGES:
        raise ValueError("Không có công cụ này")
    exe = shutil.which("winget") if WINDOWS else None
    if not exe:
        raise ValueError("Máy này không có winget nên YouTool không tự cài được. Hãy cài tay rồi bấm Kiểm tra lại.")
    if state["tool"]:
        raise ValueError("Đang cài một công cụ khác, hãy đợi xong")
    state.update(tool=tool, error="")

    def go():
        err = ""
        try:
            p = subprocess.run([exe, "install", "--id", PACKAGES[tool], "-e", "--source", "winget", "--silent", "--disable-interactivity",
                                "--accept-package-agreements", "--accept-source-agreements"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=3600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            refresh_path()
            if not have()[{"unity": "unityhub"}.get(tool, tool)]:  # mã lỗi của winget không đáng tin bằng việc công cụ đã có hay chưa
                err = (p.stdout.strip().splitlines() or [f"mã lỗi {p.returncode}"])[-1][:300]
        except (OSError, subprocess.TimeoutExpired) as e:
            err = type(e).__name__
        db.log(f"Cài {tool} không được: {err}" if err else f"Đã cài {tool}", "error" if err else "info")
        state.update(tool="", error=err and f"Cài {tool} không được: {err}")
    threading.Thread(target=go, daemon=True).start()


def try_unity() -> None:
    """Render one small shot for real: the only honest way to know the licence and the graphics card work."""
    if not unity.find():
        raise ValueError("Chưa thấy Unity Editor. Hãy cài một bản trong Unity Hub rồi bấm Kiểm tra lại.")
    if state["tool"]:
        raise ValueError("Đang bận việc khác, hãy đợi xong")
    state.update(tool="unity-test", error="", unity="")

    def go():
        t, err = time.time(), ""
        ob = [{"shape": s, "color": c, "x": x, "y": 0, "z": 1, "size": 1, "motion": m} for s, c, x, m in (("torus", "orange", -2.6, "grow"), ("sphere", "blue", 0, "bounce"), ("cube", "green", 2.6, "spin"))]
        try:
            unity.last.update(error="", at=0.0)
            spec = media.unity_spec("shot", (1280, 720), media.PALETTES[0], 4, ob)
            media._cache("unity", spec).unlink(missing_ok=True)
            media.unity_clips([spec])
            shutil.copyfile(media._cache("unity", spec), db.DATA / "unity" / "test.mp4")
        except Exception as e:
            err = str(e) or type(e).__name__
        text = f"Unity chưa dựng được: {err}" if err else f"Unity dựng được, mất {time.time() - t:.0f} giây"
        db.log(text, "error" if err else "info")
        state.update(tool="", error=err and text, unity="" if err else text)
    threading.Thread(target=go, daemon=True).start()


# ---- đăng nhập gói Claude hoặc ChatGPT -------------------------------------
_login: dict[str, subprocess.Popen] = {}


def _exe(which: str) -> str:
    if which not in ("claude", "codex"):
        raise ValueError("Chỉ có claude hoặc codex")
    return ai.claude_path() if which == "claude" else ai.codex_path()


def _seat(which: str, account: int) -> dict:
    """Where the chosen plan account keeps its sign-in."""
    a = accounts.of(account)
    if account and (not a or a["service"] != which + "_plan"):
        raise ValueError("Không có tài khoản này")
    return accounts.plan_env(which + "_plan", a)


def signed_in(which: str, account: int = 0) -> bool:
    """Ask the official program itself; its answer is only yes or no here."""
    cmd = [_exe(which), *(["auth", "status"] if which == "claude" else ["login", "status"])]
    try:
        return subprocess.run(cmd, env={**ai.clean_env(), **_seat(which, account)}, stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def who(which: str, account: int = 0) -> dict:
    """Which person is signed in, read on this computer. Only the address and plan name leave this function, never a token."""
    out = {"ok": False, "email": "", "plan": ""}
    try:
        env = {**ai.clean_env(), **_seat(which, account)}
        if which == "claude":
            r = subprocess.run([_exe(which), "auth", "status"], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            d = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
            return {"ok": bool(d.get("loggedIn")), "email": str(d.get("email") or ""), "plan": str(d.get("subscriptionType") or "")}
        out["ok"] = signed_in(which, account)
        if out["ok"]:
            f = Path(env.get("CODEX_HOME") or Path.home() / ".codex") / "auth.json"
            part = json.loads(f.read_text(encoding="utf-8"))["tokens"]["id_token"].split(".")[1]
            d = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
            out |= {"email": str(d.get("email") or ""), "plan": str((d.get("https://api.openai.com/auth") or {}).get("chatgpt_plan_type") or "")}
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, IndexError, AttributeError, ai.AIError):
        pass  # không đọc được tên thì trang chỉ ghi đã đăng nhập hay chưa
    return out


def people() -> dict:
    """Everyone signed in: {"claude_plan": {account id: who}, "codex_plan": {...}, "google": {channel id: address}}."""
    from . import studio
    todo = [(s, w, a["id"]) for s, w in accounts.PLANS.items() for a in accounts.rows(s) or [{"id": 0}]]
    with ThreadPoolExecutor(4) as ex:
        got = list(ex.map(lambda x: who(x[1], x[2]), todo))
    out = {s: {} for s in accounts.PLANS}
    for (s, _, i), g in zip(todo, got):
        out[s][i] = g
    return {**out, "google": {c["id"]: studio.address(c["id"]) for c in db.q("SELECT id FROM channels")}}


def login(which: str, account: int = 0) -> None:
    """Open the official sign-in in a window of its own on this computer."""
    _exe(which)
    if not WINDOWS:
        raise ValueError("Trên máy này hãy chạy lệnh đăng nhập ghi ở dưới")
    if (p := _login.get(which)) and p.poll() is None:
        raise ValueError("Cửa sổ đăng nhập đang mở. Hãy làm xong ở đó.")
    _login[which] = subprocess.Popen([sys.executable, "-m", "app.login", which], cwd=Path(__file__).parents[1], env={**os.environ, **_seat(which, account)}, creationflags=subprocess.CREATE_NEW_CONSOLE)


# ---- các bước của trang Bắt đầu --------------------------------------------
def ai_mark() -> list:
    """Changes whenever the chosen brain or its sign-in does, so an old successful test no longer counts."""
    p = config.get("ai_provider")
    how = config.get("claude_auth") if p == "claude_agent" else config.get("codex_auth") if p == "codex" else ""
    k = {"claude_agent": "anthropic_key", "anthropic": "anthropic_key", "codex": "codex_key", "openai": "openai_key"}.get(p)
    return [p, how, accounts.sign_of(k) if k and how != "plan" else ""]


def voice_mark() -> str:
    return accounts.sign_of("elevenlabs_key")


def setup(goals: bool) -> dict:
    p, t = config.get("ai_provider"), have()
    return {"windows": WINDOWS, "tools": t, "installing": state["tool"], "error": state["error"], "unity": state["unity"], "unity_version": unity.version(unity.find()) if t.get("unity") else "", "done": {
        "may": t["ffmpeg"] and t["chrome"],
        "ai": p in ("mcp", "demo") or p != "none" and config.get("ai_ok") == ai_mark(),
        "giong": config.get("elevenlabs_key") != "" and config.get("voice_ok") == voice_mark(),
        "kenh": bool(db.one("SELECT 1 FROM channels WHERE status='ok'")),
        "muctieu": goals,
        "dang": bool(config.get("mode_chosen"))}}
