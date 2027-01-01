"""Narration through ElevenLabs, one clip per scene, with timed captions."""
import array
import base64
import json
import math
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

import httpx

from . import accounts, ai, config, db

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
    return [{"id": v["voice_id"], "name": v.get("name", ""), "labels": v.get("labels") or {}, "langs": [x.get("language") for x in v.get("verified_languages") or []]} for v in r.json().get("voices", [])]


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


KINDS = {  # giới tính, tuổi, độ cao thêm vào; độ cao chỉ tăng nhiều khi phải mượn giọng người kể
    "girl": ("female", "young", 1.08), "boy": ("male", "young", 1.14), "woman": ("female", "middle_aged", 1.0), "man": ("male", "middle_aged", 1.0),
    "old_woman": ("female", "old", 1.0), "old_man": ("male", "old", .96), "creature": ("", "young", 1.2)}
BORROWED = {"girl": 1.2, "boy": 1.14, "woman": 1.07, "man": .88, "old_woman": .94, "old_man": .82, "creature": 1.32}


def casting(script, lang, pid=None) -> dict:
    """A voice for every character who speaks: {name: {"id", "pitch"}}. Once chosen it stays, so a character sounds the same in every video."""
    roles = {a["name"]: a for s in script["scenes"] if s.get("act") and s["act"].get("speaker") for a in s["act"]["cast"] if a["name"] == s["act"]["speaker"]}
    if not roles or not config.get("elevenlabs_key"):
        return {}
    teller = voice_for(lang)
    p = db.one("SELECT settings FROM projects WHERE id=?", pid) if pid else None
    known = (db.loads(p["settings"], {}) if p else {}).get("giong", {}).get(lang, {})
    try:
        have, seen = [v for v in list_voices() if v["id"] != teller], True
    except (VoiceError, httpx.HTTPError):  # khoá chỉ được đọc, không được xem danh sách giọng
        have, seen = [], False
    out, new = {}, {}
    for name, a in roles.items():
        kind, was = a.get("voice") if a.get("voice") in KINDS else "woman", known.get(str(a["model"]))
        if was and (not seen or len(accounts.rows("elevenlabs_key")) > 1 or was["id"] == teller or any(v["id"] == was["id"] for v in have)):
            out[name] = was
            continue
        sex, age, pitch = KINDS[kind]
        used = [x["id"] for x in (*known.values(), *new.values())]
        def fit(v):
            b = v["labels"]
            return ((b.get("language") == lang or lang in v["langs"]) * 4 + (not sex or b.get("gender") == sex) * 6 + (b.get("age", "").replace(" ", "_").replace("-", "_") == age) * 2
                    - (bool(sex) and b.get("gender") in ("male", "female") and b["gender"] != sex) * 20 - used.count(v["id"]) * 3)
        best = max(have, key=fit, default=None)
        if best and fit(best) > 0:
            new[str(a["model"])] = {"id": best["id"], "pitch": round(pitch * (1.06 if best["id"] in used else 1), 3)}
        else:
            new[str(a["model"])] = {"id": teller, "pitch": round(BORROWED[kind] * (1 + .05 * used.count(teller)), 3)}
        out[name] = new[str(a["model"])]
    if new and p:
        s = db.loads(db.one("SELECT settings FROM projects WHERE id=?", pid)["settings"], {})
        s.setdefault("giong", {}).setdefault(lang, {}).update(new)
        db.update("projects", pid, settings=json.dumps(s, ensure_ascii=False))
    return out


def duration(path) -> float:
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, timeout=60)
    return float(p.stdout.strip())


def speak(text: str, lang: str, out: Path, previous: str = "", who: dict | None = None) -> list[tuple[float, float, str]]:
    """Write one narration clip; returns caption chunks (start, end, text). Reuses a finished clip. who: a character's own voice."""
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
        url = f"{API}/v1/text-to-speech/{who['id'] if who else voice_for(lang)}/with-timestamps"

        def order():
            r = httpx.post(url, headers=_headers(), json=body, timeout=300)
            if r.status_code in (400, 422) and body.pop("previous_text", None):  # model không nhận ngữ cảnh trước
                r = httpx.post(url, headers=_headers(), json=body, timeout=300)
            if r.status_code >= 400:
                raise VoiceError(f"ElevenLabs trả lỗi {r.status_code}: {r.text[:200]}")
            ai.record("voice", len(text), 0, lang)
            return r.json()
        d = accounts.run("elevenlabs_key", order)
        tmp.write_bytes(base64.b64decode(d["audio_base64"]))
        align = d.get("alignment")
        if who and abs(who["pitch"] - 1) > .005:  # đổi độ cao, giữ nguyên độ dài nên mốc thời gian vẫn đúng
            high = tmp.with_suffix(".cao.mp3")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(tmp), "-af", f"aresample=44100,asetrate={round(44100 * who['pitch'])},aresample=44100,atempo={1 / who['pitch']:.5f}", "-b:a", "192k", str(high)], check=True, timeout=120)
            high.replace(tmp)
    chunks = _chunks(text, duration(tmp), align, lang)
    sounds, starts = (align or {}).get("characters") or [], (align or {}).get("character_start_times_seconds") or []
    out.with_suffix(".lips").write_text(json.dumps(list(zip(starts, sounds)) if len(starts) == len(sounds) else [], ensure_ascii=False), encoding="utf-8")
    marks.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out)
    return chunks


VOWELS = {"a": (1.0, .15), "e": (.75, .6), "i": (.45, .95), "y": (.45, .95), "o": (.8, -.75), "u": (.45, -1.0)}  # độ mở, độ bè (-1 chu môi, 1 bè ngang)


def lips(path: Path, chunks, fps: int) -> list[tuple[float, float, float]]:
    """How a mouth moves to a voice clip, per frame: how open, how wide or round, and whether it is speaking. Loudness opens it, letters shape it."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "12000", "-f", "s16le", "-"], capture_output=True, timeout=120, check=True).stdout
    pcm = array.array("h", raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        pcm.byteswap()
    step, n = 12000 / fps, math.ceil(len(pcm) * fps / 12000)
    loud = []
    for f in range(n):
        part = pcm[int(f * step):int((f + 1) * step)]
        loud.append(math.sqrt(sum(x * x for x in part) / len(part)) if part else 0.0)
    top = sorted(loud)[int(len(loud) * .9)] if loud else 0
    if top < 30:
        return []
    marks = out if (out := json.loads(path.with_suffix(".lips").read_text(encoding="utf-8")) if path.with_suffix(".lips").exists() else []) else [
        (a + (b - a) * i / len(x), ch) for a, b, x in chunks for i, ch in enumerate(x)]
    keys = []  # lúc nào, mở bao nhiêu, hình gì
    for at, ch in marks:
        base = unicodedata.normalize("NFD", ch.lower())
        if base[:1] in VOWELS:
            big, wide = VOWELS[base[0]]
            keys.append((at, big, 0.0 if "\u031b" in base else wide))  # ơ, ư không chu môi
        elif base[:1] in tuple("mbp"):
            keys.append((at, .05, 0.0))
    res, k, big, wide, was = [], 0, .8, 0.0, 0.0
    for f in range(n + round(.4 * fps)):
        t = (f + 1) / fps + .03  # môi đi trước tiếng một chút
        while k < len(keys) and keys[k][0] <= t:
            k += 1
        want = keys[k - 1][1:] if k else (.8, 0.0)
        big, wide = big + (want[0] - big) * min(1, 16 / fps), wide + (want[1] - wide) * min(1, 11 / fps)
        x = loud[f] / top if f < n else 0.0
        x = max(0.0, min(1.0, (x - .07) / .75)) ** .7 * big
        was += (x - was) * min(1, (24 if x > was else 15) / fps)
        res.append((round(was, 3), round(wide, 3)))
    heard = [f for f in range(n) if loud[f] > top * .1]
    a, b, soft = heard[0], heard[-1], max(1, round(.12 * fps))
    return [(x, w, round(max(0.0, min(1.0, (f - a + 2 * soft) / soft, (b + 2 * soft - f) / soft)), 3)) for f, (x, w) in enumerate(res)]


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
