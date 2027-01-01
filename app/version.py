"""Which version is running, and whether GitHub has a newer one. Read once at start, so a pull without a restart still shows the old one."""
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).parents[1]
state = {"rev": "", "at": 0, "newer": False}
_sha, _asked = "", 0.0


def _git(*a) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *a], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, env=None, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def read():
    global _sha
    try:
        _sha, rev, at = _git("log", "-1", "--format=%H %h %ct").stdout.split()
        state.update(rev=rev, at=int(at))
    except (OSError, subprocess.SubprocessError, ValueError):  # bản Docker hoặc tải bằng zip không có git
        pass


def look():
    """Ask GitHub at most every three hours, without holding up the page."""
    global _asked
    if not _sha or time.time() - _asked < 3 * 3600:
        return
    _asked = time.time()

    def go():
        try:
            top = _git("ls-remote", "origin", "refs/heads/main").stdout.split()
            if top:
                state["newer"] = top[0] != _sha and _git("merge-base", "--is-ancestor", top[0], _sha).returncode != 0
        except (OSError, subprocess.SubprocessError):
            pass
    threading.Thread(target=go, daemon=True).start()


read()
