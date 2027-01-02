"""Several accounts for every AI service. When a paid key runs out of credit the next one takes over.

Two things never happen here on purpose: hopping between accounts because of a speed limit (the providers forbid getting around those),
and hopping between Claude or ChatGPT plans. A plan that is used up waits for its reset, or the backup brain steps in."""
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from . import config, db

PLANS = {"claude_plan": "claude", "codex_plan": "codex"}
NAMES = {"claude_plan": "Gói Claude", "codex_plan": "Gói ChatGPT", "anthropic_key": "Claude API", "codex_key": "OpenAI API cho Codex", "openai_key": "API kiểu OpenAI", "elevenlabs_key": "ElevenLabs",
         "image_key": "Ảnh AI", "meshy_key": "Meshy", "hyper3d_key": "Hyper3D", "hyper3d_mcp": "Hyper3D qua MCP", "fal_key": "fal.ai"}
REST = 6 * 3600  # hết tiền mà dịch vụ không nói khi nào có lại thì sau từng này thử lại
EMPTY = re.compile(r"trả lỗi 402|insufficient[_ -]?(quota|credit|fund|balance)|not enough credit|quota_exceeded|exceeded your (current|monthly) (quota|spend)|credit balance is too low|exhausted balance|"
                   r"specified api usage limits|billing_hard_limit|billing_not_active|quota exceeded\. check your plan", re.I)
DEAD = re.compile(r"trả lỗi 401|invalid_api_key|incorrect api key|invalid x-api-key|authentication_error|API key không (dùng được|đúng)", re.I)
PLAN_OUT = re.compile(r"usage limit|hit your (\w+ )?limit|limit reached|out of (extra )?usage", re.I)
_now = threading.local()


def state(text: str) -> str:
    """What a service's refusal says about the account: 'empty', 'bad', or '' for anything another account wouldn't solve."""
    if "unusual_activity" in text.lower():  # dịch vụ nghi ngờ tài khoản: dừng lại cho chủ kênh xem, không lách sang tài khoản khác
        return ""
    return "empty" if EMPTY.search(text) else "bad" if DEAD.search(text) else ""


def rows(service) -> list[dict]:
    return db.q("SELECT * FROM accounts WHERE service=? ORDER BY position,id", service)


def rested(a) -> bool:
    return a["state"] == "ok" or a["state"] == "empty" and (a["until"] or 0) <= time.time()


def ready(service) -> list[dict]:
    """In the order they are used. A free tier is only used when the owner put it first: free tiers are for personal use."""
    return [a for i, a in enumerate(rows(service)) if rested(a) and (i == 0 or a["tier"] != "free")]


def first(service) -> dict | None:
    return next(iter(ready(service)), None) or next(iter(rows(service)), None)


def current() -> int | None:
    return getattr(_now, "id", None)


def secret(key: str) -> str:
    a = getattr(_now, "row", None)
    if not a or a["service"] != key:
        a = first(key)
    return config.decrypt(a["secret"]) if a and a["secret"] else ""


def put(key: str, value: str) -> None:
    """A key saved from elsewhere replaces the one in use, or becomes the first account."""
    a = first(key)
    if not value:
        if a:
            db.run("DELETE FROM accounts WHERE id=?", a["id"])
    elif a:
        db.update("accounts", a["id"], secret=config.encrypt(value), state="ok", until=None, error="", tier="")
    else:
        add(key, "", value)


@contextmanager
def using(a: dict | None):
    old = getattr(_now, "id", None), getattr(_now, "row", None)
    _now.id, _now.row = (a["id"], a) if a else (None, None)
    try:
        yield
    finally:
        _now.id, _now.row = old


def of(xid) -> dict | None:
    return db.one("SELECT * FROM accounts WHERE id=?", xid) if xid else None


def mark(a, what: str, why: str, until: float | None = None):
    db.update("accounts", a["id"], state=what, until=until if what == "empty" else None, error=why[:200])


def _reset_time(a) -> float:
    if a["service"] == "elevenlabs_key":
        try:
            with using(a):
                at = _eleven().get("next_character_count_reset_unix") or 0
            if at > time.time():
                return at + 60
        except Exception:  # khoá không được xem thông tin gói
            pass
    return time.time() + REST


def run(service: str, fn):
    """Do one paid call with the first usable account, moving on only when an account is out of credit or its key is dead."""
    todo, problem = ready(service) or rows(service)[:1] or [None], None
    for i, a in enumerate(todo):
        try:
            with using(a):
                out = fn()
            if a and a["state"] != "ok":
                mark(a, "ok", "")
            return out
        except Exception as e:
            what = state(str(e))
            if problem and "voice_not_found" in str(e):  # giọng riêng của tài khoản trước, tài khoản này không có
                continue
            if not what or not a:
                raise
            mark(a, what, str(e), _reset_time(a) if what == "empty" else None)
            problem = problem or e
            left = [b for b in todo[i + 1:]]
            db.log(f"{NAMES[service]}: tài khoản {a['name']} " + ("hết hạn mức" if what == "empty" else "có key không dùng được") + (f", chuyển sang {left[0]['name']}" if left else ", không còn tài khoản nào khác"), "warn")
    wakes = [b["until"] for b in rows(service) if b["state"] == "empty" and b["until"]]
    if wakes:
        problem.wait = max(600, min(REST, min(wakes) - time.time()))
    raise problem


# ---- gói Claude và ChatGPT: mỗi tài khoản một thư mục đăng nhập ---------------------
def home(a) -> Path | None:
    """None means the sign-in the computer already has."""
    return db.DATA / "tai-khoan" / str(a["id"]) if a and a["tier"] != "may" else None


def plan_env(service: str, a=None) -> dict:
    h = home(a or next(iter(rows(service)), None))
    if not h:
        return {}
    h.mkdir(parents=True, exist_ok=True)
    return {"CLAUDE_CONFIG_DIR" if service == "claude_plan" else "CODEX_HOME": str(h.resolve())}


def plan_rest(service: str, text: str, at: float | None = None):
    """Seconds to wait when this answer means the plan is used up, else 0. The wait is remembered for the page and the next jobs."""
    if not at and not PLAN_OUT.search(text):
        return 0
    at = at if at and at > time.time() else time.time() + 3600
    if not (a := next(iter(rows(service)), None)):
        a = of(_machine(service))
    mark(a, "empty", text, at)
    return max(300, at - time.time())


def _machine(service) -> int:
    return db.insert("accounts", service=service, name="Đăng nhập sẵn trên máy", tier="may", position=0)


# ---- trang quản lý -----------------------------------------------------------------
def public() -> dict:
    today = {r["account"]: r for r in db.q("SELECT account,COUNT(*) n,SUM(units) units,SUM(usd) usd FROM usage WHERE day=? AND account IS NOT NULL GROUP BY account", config.today())}
    out = {}
    for s in NAMES:
        rs, use = rows(s), (first(s) or {}).get("id") if s not in PLANS else None
        out[s] = [{"id": a["id"], "name": a["name"], "state": "ok" if rested(a) else a["state"], "until": a["until"] if a["state"] == "empty" else None, "error": a["error"], "tier": a["tier"], "left": a["left_"],
                   "tail": _tail(a), "using": a["id"] == use if use else i == 0, "today": {k: today[a["id"]][k] for k in ("n", "units", "usd")} if a["id"] in today else None} for i, a in enumerate(rs)]
        if s in PLANS and not rs:  # chưa thêm gói nào thì vẫn cho thấy đăng nhập sẵn của máy
            out[s] = [{"id": 0, "name": "Đăng nhập sẵn trên máy", "state": "ok", "until": None, "error": "", "tier": "may", "left": "", "tail": "", "using": True, "today": None}]
    return out


def _tail(a) -> str:
    """The last four characters, enough for the owner to tell their keys apart."""
    k = config.decrypt(a["secret"]) if a["secret"] and a["service"] != "hyper3d_mcp" else ""
    return k[-4:] if len(k) >= 16 else ""


def add(service: str, name: str, key: str = "") -> int:
    if service not in NAMES:
        raise ValueError("Không có dịch vụ này")
    if service == "hyper3d_mcp":
        raise ValueError("Hyper3D qua MCP không dùng key, hãy bấm Đăng nhập Hyper3D")
    key, rs = key.strip(), rows(service)
    if service in PLANS:
        if not rs:
            _machine(service)
            rs = rows(service)
    elif not key:
        raise ValueError("Hãy nhập API key")
    elif any(a["secret"] and config.decrypt(a["secret"]) == key for a in rs):
        raise ValueError("Key này đã có trong danh sách")
    return db.insert("accounts", service=service, name=name.strip()[:60] or f"Tài khoản {len(rs) + 1}", secret=config.encrypt(key) if key else "", position=max([a["position"] for a in rs], default=-1) + 1)


def _must(xid) -> dict:
    if not (a := of(xid)):
        raise ValueError("Không có tài khoản này")
    return a


def prefer(xid):
    a = _must(xid)
    db.update("accounts", xid, position=min(b["position"] for b in rows(a["service"])) - 1)


def remove(xid):
    a = _must(xid)
    if a["tier"] == "may" and len(rows(a["service"])) > 1:
        raise ValueError("Hãy xoá các tài khoản khác trước. Tài khoản này là đăng nhập sẵn của máy.")
    if a["service"] in PLANS and (h := home(a)):
        shutil.rmtree(h, ignore_errors=True)
    if a["service"] == "hyper3d_mcp":
        from . import hyper
        hyper.forget(a)
    db.run("DELETE FROM accounts WHERE id=?", xid)


def _eleven() -> dict:
    from . import voice
    r = httpx.get(voice.API + "/v1/user/subscription", headers=voice._headers(), timeout=30)
    if r.status_code >= 400:
        raise voice.VoiceError(f"ElevenLabs trả lỗi {r.status_code}: {r.text[:200]}")
    return r.json()


def _models(url, head, name):
    r = httpx.get(url, headers=head, timeout=30)
    if r.status_code >= 400:
        raise ValueError(f"{name} trả lỗi {r.status_code}: {r.text[:200]}")


def check(xid) -> str:
    """Prove one account works, for free where the service allows it."""
    from . import gen, hyper, voice
    a = _must(xid)
    s, said = a["service"], "Key dùng được"
    if s in PLANS:
        raise ValueError("Với gói, hãy bấm Lưu và kiểm tra kết nối")
    if s in ("fal_key", "image_key"):
        db.update("accounts", xid, state="ok", until=None, error="")
        return "Dịch vụ này không có cách kiểm tra miễn phí. YouTool sẽ thử lại tài khoản này ở lần dùng tới."
    if s == "hyper3d_mcp":
        said = hyper.check(a)
        db.update("accounts", xid, state="ok", until=None, error="")
        return said
    extra = {}
    try:
        with using(a):
            key = config.get(s)
            if s == "elevenlabs_key":
                try:
                    d = _eleven()
                    left = max(0, d.get("character_limit", 0) - d.get("character_count", 0))
                    extra = {"tier": "free" if d.get("tier") == "free" else str(d.get("tier") or ""), "left_": f"còn {left:,} ký tự".replace(",", ".")}
                    said = f"Key dùng được, {extra['left_']}"
                except voice.VoiceError as e:
                    if state(str(e)) == "bad" and "missing_permissions" not in str(e):
                        raise
                    voice.list_voices()
                    said = "Key dùng được, nhưng không được phép xem số ký tự còn lại"
            elif s in ("meshy_key", "hyper3d_key"):
                said = gen.check(s[:-4])
                extra = {"left_": said.split(", ", 1)[1]} if ", " in said else {}
            elif s == "anthropic_key":
                _models(os.environ.get("YOUTOOL_ANTHROPIC_API", "https://api.anthropic.com") + "/v1/models?limit=1", {"x-api-key": key, "anthropic-version": "2023-06-01"}, "Claude API")
            else:
                _models(("https://api.openai.com/v1" if s == "codex_key" else config.get("openai_base").rstrip("/")) + "/models", {"Authorization": f"Bearer {key}"}, NAMES[s])
    except Exception as e:
        if what := state(str(e)):
            mark(a, what, str(e), time.time() + REST)
        raise
    db.update("accounts", xid, state="ok", until=None, error="", **extra)
    return said


def sign_of(service: str) -> str:
    """Changes when the owner replaces their first key, not when YouTool moves between accounts."""
    a = db.one("SELECT secret FROM accounts WHERE service=? ORDER BY id LIMIT 1", service)
    return a["secret"][-12:] if a else ""


def adopt() -> None:
    """Keys saved before there were accounts become the first account of their service."""
    import json
    for s in NAMES:
        r = db.one("SELECT value FROM settings WHERE key=?", s)
        if r and (v := json.loads(r["value"])) and not rows(s):
            db.insert("accounts", service=s, name="Tài khoản 1", secret=v, position=0)
        if r:
            db.run("DELETE FROM settings WHERE key=?", s)
