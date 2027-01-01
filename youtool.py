"""Starts YouTool without a visible window: python youtool.py. On Windows, --autostart on|off runs it at sign-in."""
import os
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"  # hiện trong Task Manager > Startup apps, tắt được ở đó


def autostart(on: bool) -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as k:
        if on:
            winreg.SetValueEx(k, "YouTool", 0, winreg.REG_SZ, f'"{Path(sys.executable).with_name("pythonw.exe")}" "{ROOT / "youtool.py"}"')
        else:
            try:
                winreg.DeleteValue(k, "YouTool")
            except FileNotFoundError:
                pass


def main(argv: list[str]) -> int:
    os.chdir(ROOT)
    if argv[:1] == ["--autostart"] and argv[1:] in (["on"], ["off"]) and os.name == "nt":
        autostart(argv[1] == "on")
        return 0
    if argv not in ([], ["--serve"]):
        print(__doc__)
        return 2
    port = int(os.environ.get("YOUTOOL_PORT", "8080"))
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            print(f"Cổng {port} đang được dùng, có thể YouTool đã chạy rồi")
            return 1
    if not argv:  # chạy nền với cửa sổ ẩn, để ffmpeg và các chương trình con cũng không hiện cửa sổ
        exe = Path(sys.executable)
        exe = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
        (ROOT / "data").mkdir(exist_ok=True)
        with open(ROOT / "data" / "youtool.log", "ab") as log:
            kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
            subprocess.Popen([str(exe), str(ROOT / "youtool.py"), "--serve"], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             env={**os.environ, "PYTHONUTF8": "1"}, **kw)
        return 0
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=port)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
