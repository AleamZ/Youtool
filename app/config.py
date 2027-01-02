"""Settings kept in the database. Secrets are encrypted with a key file in the data folder."""
import hashlib
import hmac
import json
import os
import secrets
import threading
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo, available_timezones

from cryptography.fernet import Fernet, InvalidToken

from . import db

SECRET_KEYS = {"anthropic_key", "openai_key", "codex_key", "elevenlabs_key", "fal_key", "google_client_secret",
               "telegram_token", "render_node_token", "image_key", "meshy_key", "hyper3d_key"}
ACCOUNT_KEYS = {"anthropic_key", "openai_key", "codex_key", "elevenlabs_key", "fal_key", "image_key", "meshy_key", "hyper3d_key"}  # mỗi dịch vụ giữ được nhiều tài khoản, xem accounts.py
INTERNAL = {"admin_hash", "mcp_token", "session_key"}

EFFORTS = ("low", "medium", "high", "xhigh", "max")

DEFAULTS = {
    # vận hành
    "paused": True, "timezone": "Asia/Ho_Chi_Minh", "report_hour": 8, "publish_hour": 19,
    "videos_per_week": 3, "require_approval": False, "comic_first": True, "privacy": "public",
    "languages": ["vi"], "report_language": "vi", "niche": "", "forbidden": "",
    # bộ não
    "ai_backup": "", "ai_provider": "none",  # mỗi cách kết nối giữ cấu hình riêng, đổi qua lại không mất
    "claude_auth": "plan", "claude_model": "claude-opus-5-6", "claude_effort": "medium", "claude_research": True,
    "codex_auth": "plan", "codex_model": "gpt-6.2-sol", "codex_effort": "medium", "codex_research": True, "codex_key": "",
    "anthropic_key": "", "anthropic_model": "claude-opus-5-6", "anthropic_effort": "medium", "anthropic_research": True,
    "openai_key": "", "openai_model": "", "openai_base": "https://api.openai.com/v1",
    # giọng đọc
    "elevenlabs_key": "", "elevenlabs_model": "eleven_v4", "voices": {},
    # hình ảnh
    "use_blender": True, "engine_3d": "auto", "use_ai_video": False, "fal_key": "",
    "fal_model": "fal-ai/kling-video/v3/turbo/standard/text-to-video", "ai_clips_per_video": 2,
    "render_node_url": "", "render_node_token": "",
    "use_ai_image": False, "image_url": "https://api.openai.com/v1", "image_model": "gpt-image-2", "image_key": "", "ai_images_per_video": 6,
    "model3d_by": "none", "meshy_model": "latest", "meshy_key": "", "hyper3d_model": "Gen-2.5-Medium", "hyper3d_key": "", "ai_models_per_video": 1,
    # YouTube
    "google_client_id": "", "google_client_secret": "", "google_client_type": "web",
    # hạn mức mỗi ngày
    "plan_low": 0, "cap_ai_calls": 60, "cap_ai_usd": 10.0, "cap_voice_chars": 30000, "cap_ai_clips": 4, "cap_ai_images": 30, "cap_ai_models": 3,
    # báo cáo
    "telegram_token": "", "telegram_chat": "",
    "mode_chosen": False,  # chủ kênh đã chọn duyệt tay hay tự động ở trang Bắt đầu
}

CHANNEL_KEYS = ("niche", "forbidden", "videos_per_week", "publish_hour", "languages")  # mỗi kênh có thể đặt riêng

LANGS = {"vi": "Tiếng Việt", "en": "English", "es": "Español", "pt": "Português", "fr": "Français",
         "de": "Deutsch", "it": "Italiano", "id": "Bahasa Indonesia", "ja": "日本語", "ko": "한국어",
         "zh": "中文", "hi": "हिन्दी", "ar": "العربية", "ru": "Русский", "tr": "Türkçe", "pl": "Polski",
         "nl": "Nederlands", "th": "ไทย"}


_over = threading.local()


@contextmanager
def override(**k):
    """Other values for some settings, for what this thread does inside the block."""
    old = getattr(_over, "d", None)
    _over.d = {**(old or {}), **k}
    try:
        yield
    finally:
        _over.d = old


def _fernet() -> Fernet:
    p = db.DATA / "secret.key"
    if not p.exists():
        db.DATA.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    return Fernet(p.read_bytes())


def encrypt(s: str) -> str:
    return _fernet().encrypt(s.encode()).decode()


def decrypt(s: str) -> str:
    try:
        return _fernet().decrypt(s.encode()).decode()
    except InvalidToken as e:
        raise RuntimeError("Không giải mã được khóa đã lưu: file secret.key không khớp với dữ liệu") from e


def get(key: str):
    if key in ACCOUNT_KEYS:
        from . import accounts
        return accounts.secret(key)
    if over := getattr(_over, "d", None):
        if key in over:
            return over[key]
    row = db.one("SELECT value FROM settings WHERE key=?", key)
    if row is None:
        return DEFAULTS.get(key)
    v = json.loads(row["value"])
    return decrypt(v) if key in SECRET_KEYS and v else v


def put(key: str, value) -> None:
    if key in ACCOUNT_KEYS:
        from . import accounts
        return accounts.put(key, value)
    if key in SECRET_KEYS and value:
        value = encrypt(value)
    db.run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
           key, json.dumps(value))


_RANGES = {"report_hour": (0, 23), "publish_hour": (0, 23), "videos_per_week": (1, 21), "ai_clips_per_video": (0, 10), "ai_images_per_video": (0, 20), "ai_models_per_video": (0, 5),
           "cap_ai_calls": (0, 5000), "cap_ai_usd": (0, 10000), "cap_voice_chars": (0, 10_000_000), "cap_ai_clips": (0, 500), "cap_ai_images": (0, 1000), "cap_ai_models": (0, 100)}
_CHOICES = {"model3d_by": ("none", "meshy", "hyper3d"), "engine_3d": ("auto", "unity", "blender"), "privacy": ("public", "unlisted", "private"), "claude_effort": EFFORTS, "codex_effort": EFFORTS, "anthropic_effort": EFFORTS,
            "ai_provider": ("none", "claude_agent", "codex", "anthropic", "openai", "mcp", "demo"),
            "ai_backup": ("", "claude_agent", "codex", "anthropic", "openai"),
            "claude_auth": ("plan", "key"), "codex_auth": ("plan", "key"), "google_client_type": ("web", "desktop")}


def validate(key: str, v):
    """Check one setting coming from the dashboard or MCP; returns the cleaned value."""
    if key not in DEFAULTS:
        raise ValueError(f"Không có cài đặt '{key}'")
    d = DEFAULTS[key]
    if isinstance(d, bool):
        if not isinstance(v, bool):
            raise ValueError(f"{key}: cần true/false")
    elif isinstance(d, (int, float)):
        try:
            v = type(d)(v)
        except (TypeError, ValueError):
            raise ValueError(f"{key}: cần một con số") from None
        lo, hi = _RANGES[key]
        if not lo <= v <= hi:
            raise ValueError(f"{key}: phải từ {lo} đến {hi}")
    elif isinstance(d, str):
        if not isinstance(v, str):
            raise ValueError(f"{key}: cần chuỗi ký tự")
        v = v.strip()
        if key in _CHOICES and v not in _CHOICES[key]:
            raise ValueError(f"{key}: chỉ nhận {', '.join(_CHOICES[key])}")
        if key == "timezone" and v not in available_timezones():
            raise ValueError("timezone: không có múi giờ này")
        if key in ("render_node_url", "openai_base", "image_url") and v and not v.startswith(("http://", "https://")):
            raise ValueError(f"{key}: phải bắt đầu bằng http:// hoặc https://")
    elif key == "languages":
        if not isinstance(v, list) or not v or any(x not in LANGS for x in v):
            raise ValueError("languages: cần danh sách mã ngôn ngữ được hỗ trợ")
        v = list(dict.fromkeys(v))
    elif key == "voices":
        if not isinstance(v, dict) or any(k not in LANGS or not isinstance(x, str) or not x.isalnum() for k, x in v.items() if x):
            raise ValueError("voices: cần dạng {mã ngôn ngữ: voice_id}")
        v = {k: x for k, x in v.items() if x}
    return v


def public() -> dict:
    """All settings for display; a secret only shows whether it is set."""
    return {k: (bool(get(k)) if k in SECRET_KEYS else get(k)) for k in DEFAULTS}


def tz() -> ZoneInfo:
    return ZoneInfo(get("timezone"))


def today() -> str:
    return datetime.now(tz()).strftime("%Y-%m-%d")


# ---- quyền truy cập -------------------------------------------------------
def _hash(pw: str, salt: bytes) -> str:
    return salt.hex() + ":" + hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def set_password(pw: str) -> None:
    if len(pw) < 10:
        raise ValueError("Mật khẩu cần ít nhất 10 ký tự")
    put("admin_hash", _hash(pw, secrets.token_bytes(16)))
    put("session_key", secrets.token_hex(32))  # đăng xuất mọi phiên cũ


def check_password(pw: str) -> bool:
    h = get("admin_hash") or ""
    return bool(h) and hmac.compare_digest(h, _hash(pw, bytes.fromhex(h.split(":")[0])))


def split_brains() -> None:
    """Model, effort and web search were once shared by every brain. Give each brain its own, keeping what fits it."""
    had = {r["key"]: json.loads(r["value"]) for r in db.q("SELECT key,value FROM settings WHERE key IN ('ai_model','ai_effort','ai_research','backup_model')")}
    if not had:
        return
    def model(p, m):
        if p == "codex" or p == "openai" and m:
            put(p + "_model", m)
        elif p in ("claude_agent", "anthropic") and str(m).startswith("claude-"):
            put("claude_model" if p == "claude_agent" else "anthropic_model", m)
    if had.get("backup_model"):
        model(get("ai_backup"), had["backup_model"])
    if "ai_model" in had and get("ai_provider") != "codex":
        model(get("ai_provider"), had["ai_model"])
    for w in ("effort", "research"):
        if "ai_" + w in had:
            for p in ("claude", "codex", "anthropic"):
                put(f"{p}_{w}", had["ai_" + w])
    db.run("DELETE FROM settings WHERE key IN ('ai_model','ai_effort','ai_research','backup_model')")


def bootstrap() -> None:
    if not get("admin_hash"):
        env = os.environ.get("YOUTOOL_PASSWORD", "")
        pw = env or secrets.token_urlsafe(12)
        set_password(pw)
        if not env:
            print(f"\n*** Mật khẩu trang quản lý (chỉ hiện một lần): {pw}\n", flush=True)
    if get("ai_provider") == "claude_cli":  # tên cũ trước khi dùng Claude Agent SDK
        put("ai_provider", "claude_agent")
        put("claude_auth", "plan")
    split_brains()
    from . import accounts
    accounts.adopt()
    if not get("mcp_token"):
        put("mcp_token", secrets.token_urlsafe(32))
