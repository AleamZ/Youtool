"""Opens the official Claude or Codex sign-in: python -m app.login claude|codex [--device-auth]. YouTool never sees the login."""
import subprocess
import sys

from . import ai


def main(argv: list[str]) -> int:
    which, extra = (argv or [""])[0], argv[1:]
    try:
        if which == "codex":
            cmd = [ai.codex_path(), "login", *extra]
        elif which == "claude":
            cmd = [ai.claude_path(), "auth", "login", *extra]
        else:
            print("Cách dùng: python -m app.login claude   hoặc   python -m app.login codex")
            return 2
    except ai.AIError as e:
        print(e)
        return 1
    return subprocess.run(cmd, env=ai.clean_env()).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
