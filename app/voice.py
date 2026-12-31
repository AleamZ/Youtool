"""Narration through ElevenLabs, one clip per scene, with timed captions."""
import base64
import json
import os
import subprocess
from pathlib import Path

import httpx

from . import ai, config

API = os.environ.get("YOUTOOL_ELEVENLABS_API", "https://api.elevenlabs.io")


class VoiceError(Exception):
    pass


def _headers():
    key = config.get("elevenlabs_key")
    if not key:
        raise VoiceError("Chưa nhập ElevenLabs API key")
    return {"xi-api-key": key}


def list_voices() -> list[dict]:
    r = httpx.get(API + "/v1/voices", headers=_headers(), timeout=30)
    if r.status_code >= 400:
        raise VoiceError(f"ElevenLabs trả lỗi {r.status_code}: {r.text[:200]}")
    return [{"id": v["voice_id"], "name": v.get("name", ""), "labels": v.get("labels") or {}} for v in r.json().get("voices", [])]


def voice_for(lang: str) -> str:
    voices = config.get("voices")
    if voices.get(lang):
        return voices[lang]
    available = list_voices()
    if not available:
        raise VoiceError("Tài khoản ElevenLabs chưa có giọng nào")
    pick = next((v for v in available if v["labels"].get("language") == lang), available[0])
    config.put("voices", {**voices, lang: pick["id"]})  # giữ một giọng cố định cho mỗi ngôn ngữ
    return pick["id"]


def duration(path) -> float:
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, timeout=60)
    return float(p.stdout.strip())


def speak(text: str, lang: str, out: Path, previous: str = "") -> list[tuple[float, float, str]]:
    """Write one narration clip; returns caption chunks (start, end, text). Reuses a finished clip."""
    marks = out.with_suffix(".marks")
    if out.exists() and marks.exists():
        return [tuple(x) for x in json.loads(marks.read_text(encoding="utf-8"))]
    tmp = out.with_suffix(".tmp.mp3")
    align = None
    if config.get("ai_provider") == "demo" and not config.get("elevenlabs_key"):
        secs = max(2.0, len(text) / 15)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=f=180:d={secs}", "-af", "volume=0.05", str(tmp)],
                       check=True, timeout=60)
    else:
        if ai.used("voice")["units"] + len(text) > config.get("cap_voice_chars"):
            raise ai.CapReached("Đã hết hạn mức ký tự giọng đọc trong ngày")
        body = {"text": text, "model_id": config.get("elevenlabs_model"), "language_code": lang}
        if previous:
            body["previous_text"] = previous[-300:]
        url = f"{API}/v1/text-to-speech/{voice_for(lang)}/with-timestamps"
        r = httpx.post(url, headers=_headers(), json=body, timeout=300)
        if r.status_code in (400, 422) and body.pop("previous_text", None):  # model không nhận ngữ cảnh trước
            r = httpx.post(url, headers=_headers(), json=body, timeout=300)
        if r.status_code >= 400:
            raise VoiceError(f"ElevenLabs trả lỗi {r.status_code}: {r.text[:200]}")
        ai.record("voice", len(text), 0, lang)
        d = r.json()
        tmp.write_bytes(base64.b64decode(d["audio_base64"]))
        align = d.get("alignment")
    chunks = _chunks(text, duration(tmp), align, lang)
    marks.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out)
    return chunks


def _chunks(text, total, align, lang) -> list[tuple[float, float, str]]:
    """Split narration into caption lines, timed by the voice service or, failing that, by length."""
    size = 18 if lang in ("ja", "zh", "ko", "th") else 42
    words = list(text) if lang in ("ja", "zh", "th") else [w + " " for w in text.split()]
    lines, cur = [], ""
    for w in words:
        if cur and len(cur) + len(w) > size:
            lines.append(cur)
            cur = ""
        cur += w
    if cur.strip():
        lines.append(cur)
    joined = "".join(lines)
    ends = (align or {}).get("character_end_times_seconds") or []
    exact = align and "".join(align.get("characters", [])).strip() == joined.strip() and len(ends) >= len(joined.strip())
    out, pos, start = [], 0, 0.0
    for ln in lines:
        pos += len(ln)
        end = ends[min(pos, len(ends)) - 1] if exact else total * pos / len(joined)
        end = min(total, max(end, start + 0.1))
        out.append((round(start, 3), round(end, 3), ln.strip()))
        start = end
    return out


def srt(chunks) -> str:
    def t(s):
        ms = round(s * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
    return "\n".join(f"{i}\n{t(a)} --> {t(b)}\n{x}\n" for i, (a, b, x) in enumerate(chunks, 1))
