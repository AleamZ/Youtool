"""Films acted scenes with Blender, for owners who want a richer picture than Unity's and accept a longer wait.
The scene numbers are the same for both, so a project can switch between them at any time."""
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import activity, config, db

HERE = Path(__file__).with_name("blender_stage.py")
SAMPLES = 16  # trên 16 gần như không thấy khác mà lâu gấp đôi
STALL = 1200  # không ra thêm khung nào trong từng này giây thì coi như treo


class StageError(Exception):
    pass


def ready() -> bool:
    return bool(config.get("use_blender") and not config.get("render_node_url") and shutil.which("blender"))


def films() -> bool:
    """Whether character films go through Blender: the owner chose it, or there is no Unity here."""
    from . import unity
    return ready() and (config.get("engine_3d") == "blender" or not unity.stage())


def stamp() -> str:
    return hashlib.sha256(HERE.read_bytes()).hexdigest()[:10]


def render(clips: list[dict], each=None, samples=SAMPLES) -> None:
    """Frames f_0001.jpg... into each clip's folder. Frames already there are kept, so a stop or a crash costs nothing.
    `each` is called with a clip as soon as all its frames exist."""
    total, left, started = sum(c["frames"] for c in clips), list(clips), time.time()
    shots = lambda c: len(list(Path(c["folder"]).glob("f_????.jpg")))
    had = {c["folder"]: shots(c) for c in clips}
    first = sum(had.values())
    with tempfile.TemporaryDirectory(dir=db.DATA) as work:
        spec, log = Path(work) / "clips.json", Path(work) / "log.txt"
        spec.write_text(json.dumps({"clips": clips, "work": work, "engine": os.environ.get("YOUTOOL_BLENDER_ENGINE", "EEVEE"), "samples": samples}), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("YOUTOOL_")}
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        with open(log, "wb") as f:
            try:
                p = subprocess.Popen(["blender", "-b", "--factory-startup", "--disable-autoexec", "-P", str(HERE), "--", str(spec)], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=env, creationflags=flags)
            except OSError as e:
                raise StageError(f"Không mở được Blender: {type(e).__name__}") from None
            try:
                best, moved = first, time.time()
                while True:
                    over = p.poll() is not None
                    for c in left[:]:
                        had[c["folder"]] = shots(c)
                        if had[c["folder"]] < c["frames"]:
                            break  # quay lần lượt, cảnh sau chưa bắt đầu
                        left.remove(c)
                        if each:
                            each(c)
                    done = sum(had.values())
                    if done > best:
                        best, moved = done, time.time()
                    if over:
                        break
                    if time.time() - moved > STALL:
                        raise StageError("Blender đứng yên quá lâu")
                    pace = (time.time() - started) / (done - first) if done - first > 20 else 0
                    rest = math.ceil((total - done) * pace / 60)
                    activity.say(f"Blender đang quay {done * 100 // max(1, total)}%" + (f", còn khoảng {rest // 60} giờ {rest % 60} phút" if rest >= 60 else f", còn khoảng {rest} phút" if rest else ""))
                    try:
                        p.wait(3)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
        if left:
            text = log.read_text(encoding="utf-8", errors="replace").splitlines()
            (db.DATA / "blender-loi.txt").write_text("\n".join(text[-200:]), encoding="utf-8")
            why = next((x.strip() for x in reversed(text) if "Error" in x), "") or "dừng giữa chừng"
            raise StageError(f"Blender chưa quay xong: {why[:200]}")
