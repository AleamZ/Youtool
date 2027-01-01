"""Which models each connected service really offers this owner, asked from the service itself."""
import asyncio
import json
import os
import re
import subprocess
import tempfile
import time

import httpx

from . import accounts, ai, config, voice

KEEP = 3600
FREE = {"openai_model", "image_model"}  # dịch vụ kiểu OpenAI có nơi không liệt kê đủ, nên cho gõ tên khác
NOT_TEXT = re.compile(r"embed|tts|whisper|transcri|dall-e|image|moderation|audio|realtime|sora|rerank|video|speech", re.I)
PICTURE = re.compile(r"image|dall-e|flux|imagen|banana|seedream|ideogram|diffusion|recraft|midjourney|qwen-vl-max-paint", re.I)
MESHY = [("latest", "Mới nhất"), ("meshy-7.5", "Meshy 7.5"), ("meshy-7.1", "Meshy 7.1"), ("meshy-6-lite", "Meshy 6 Lite")]
HYPER = [(f"Gen-2.5-{x}", f"Gen-2.5 {y}") for x, y in (("Extreme-Low", "rất thấp"), ("Low", "thấp"), ("Medium", "vừa"), ("High", "cao"), ("Extreme-High", "rất cao"))]
_kept: dict = {}


def _get(name, url, **kw) -> dict | list:
    try:
        r = httpx.get(url, timeout=30, **kw)
    except httpx.HTTPError as e:
        raise ValueError(f"Không gọi được {name}: {e}") from None
    if r.status_code >= 400:
        raise ValueError(f"{name} trả lỗi {r.status_code}: {r.text[:200]}")
    try:
        return r.json()
    except ValueError:
        raise ValueError(f"{name} không trả về danh sách model") from None


def _efforts(xs) -> list[str]:
    return [x for x in config.EFFORTS if x in xs]


def _key(k, name) -> str:
    if not (v := config.get(k)):
        raise ValueError(f"Thêm tài khoản {name} trước, YouTool mới hỏi được danh sách model")
    return v


def _claude_plan() -> list[dict]:
    """Claude Code says which models the plan has when it starts, before any question is asked."""
    exe = ai.claude_path()
    import claude_agent_sdk as sdk
    keep = ai.clean_env()
    env = {k: "" for k in os.environ if k not in keep and k != "CLAUDE_CODE_ENTRYPOINT"} | accounts.plan_env("claude_plan")

    async def go(d):
        async with asyncio.timeout(60):
            async with sdk.ClaudeSDKClient(sdk.ClaudeAgentOptions(cwd=d, env=env, cli_path=exe, tools=[], setting_sources=[], skills=[], strict_mcp_config=True)) as c:
                return (await c.get_server_info() or {}).get("models") or []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        try:
            got = asyncio.run(go(d))
        except Exception as e:
            raise ValueError(f"Claude Code không trả về danh sách model: {str(e)[:200]}") from None
    out = []
    for m in got:
        x = m.get("resolvedModel") or m.get("value") or ""
        if m.get("value") == "default" or not x:
            continue
        about = str(m.get("description") or "").split(" · ")
        out.append({"id": x, "name": about[0] if len(about) > 1 else m.get("displayName") or x, "efforts": _efforts(m.get("supportedEffortLevels") or [])})
    return out


def _claude_api() -> list[dict]:
    key, out, after = _key("anthropic_key", "Claude API"), [], ""
    for _ in range(10):
        d = _get("Claude API", os.environ.get("YOUTOOL_ANTHROPIC_API", "https://api.anthropic.com") + "/v1/models", params={"limit": 1000, **({"after_id": after} if after else {})},
                 headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
        for m in d.get("data") or []:
            e = (m.get("capabilities") or {}).get("effort") or {}
            out.append({"id": m["id"], "name": m.get("display_name") or m["id"], "efforts": _efforts([k for k, v in e.items() if isinstance(v, dict) and v.get("supported")])})
        after = d.get("last_id")
        if not d.get("has_more") or not after:
            break
    return out


def _codex() -> list[dict]:
    plan, env = config.get("codex_auth") == "plan", ai.clean_env()
    if plan:
        env |= accounts.plan_env("codex_plan")
    else:
        env["CODEX_API_KEY"] = _key("codex_key", "OpenAI API")
    try:
        p = subprocess.run([ai.codex_path(), "debug", "models"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        got = json.loads(p.stdout)["models"]
    except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        raise ValueError("Codex không trả về danh sách model") from None
    return [{"id": m["slug"], "name": m.get("display_name") or m["slug"], "efforts": _efforts([x.get("effort") for x in m.get("supported_reasoning_levels") or []])}
            for m in got if m.get("visibility") == "list" and (plan or m.get("supported_in_api", True))]


def _compatible(key, base, name, fits) -> list[dict]:
    d = _get(name, config.get(base).rstrip("/") + "/models", headers={"Authorization": f"Bearer {_key(key, name)}"})
    got = d.get("data") or d.get("models") if isinstance(d, dict) else d
    ids = [m.get("id") or m.get("name") if isinstance(m, dict) else m for m in got if isinstance(m, (dict, str))] if isinstance(got, list) else []
    return sorted(({"id": x, "name": x, "other": not fits(x)} for x in dict.fromkeys(ids) if isinstance(x, str) and x), key=lambda m: (m["other"], m["id"]))


def _eleven() -> list[dict]:
    d = _get("ElevenLabs", voice.API + "/v1/models", headers={"xi-api-key": _key("elevenlabs_key", "ElevenLabs")})
    want, out = set(config.get("languages")), []
    for m in d if isinstance(d, list) else []:
        if m.get("can_do_text_to_speech"):
            has = {str(x.get("language_id", "")).split("-")[0] for x in m.get("languages") or []}
            lacks = [config.LANGS[x] for x in config.LANGS if x in want - has] if has else []
            out.append({"id": m["model_id"], "name": m.get("name") or m["model_id"], "note": "Không có " + ", ".join(lacks) if lacks else f"{len(has)} ngôn ngữ" if has else ""})
    return out


def _fal() -> list[dict]:
    out, after = [], None
    key = config.get("fal_key")  # không có key vẫn xem được danh sách
    for _ in range(10):
        d = _get("fal.ai", os.environ.get("YOUTOOL_FAL_LIST", "https://api.fal.ai/v1") + "/models", params={"category": "text-to-video", "status": "active", "limit": 100, **({"cursor": after} if after else {})},
                 headers={"Authorization": f"Key {key}"} if key else {})
        out += [{"id": m["endpoint_id"], "name": (m.get("metadata") or {}).get("display_name") or m["endpoint_id"]} for m in d.get("models") or []]
        after = d.get("next_cursor")
        if not after:
            break
    return out


def _fixed(xs):
    return lambda: [{"id": a, "name": b} for a, b in xs]


ASK = {"claude_model": lambda: _claude_plan() if config.get("claude_auth") == "plan" else _claude_api(), "anthropic_model": _claude_api, "codex_model": _codex,
       "openai_model": lambda: _compatible("openai_key", "openai_base", "API kiểu OpenAI", lambda x: not NOT_TEXT.search(x)),
       "image_model": lambda: _compatible("image_key", "image_url", "Dịch vụ ảnh", lambda x: bool(PICTURE.search(x))),
       "elevenlabs_model": _eleven, "fal_model": _fal, "meshy_model": _fixed(MESHY), "hyper3d_model": _fixed(HYPER)}


def offered(what: str, auth: str = "", again: bool = False) -> dict:
    """auth: the way of signing in picked on the page but maybe not saved yet."""
    how = {"claude_model": "claude_auth", "codex_model": "codex_auth"}.get(what)
    use = {how: config.validate(how, auth)} if how and auth else {}
    with config.override(**use):
        s = {"claude_model": "claude_plan" if config.get("claude_auth") == "plan" else "anthropic_key", "anthropic_model": "anthropic_key", "codex_model": "codex_plan" if config.get("codex_auth") == "plan" else "codex_key"}.get(what, what.replace("_model", "_key"))
        a = accounts.first(s) if s not in accounts.PLANS else next(iter(accounts.rows(s)), None)
        mark = (s, a and a["id"], a and a["secret"], config.get("openai_base"), config.get("image_url"), tuple(config.get("languages")))
        old = _kept.get(what)
        if again or not old or old[0] != mark or old[1] < time.time() - KEEP:
            try:
                got = list({m["id"]: m for m in ASK[what]()}.values())
            except ai.AIError as e:
                raise ValueError(str(e)) from None
            if not got:
                raise ValueError("Dịch vụ này không trả về model nào")
            old = _kept[what] = (mark, time.time(), got)
    return {"models": old[2], "free": what in FREE}
