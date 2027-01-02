"""The owner's view of a project's 3D characters: who they are, how they sound, where eyes and mouth sit, and a quick trial shot."""
import hashlib
import json
import shutil
import threading
import time
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from . import acting, ai, config, db, film, gen, local, media, project, stage, unity, voice

KEEP = 6  # số cảnh quay thử giữ lại cho mỗi dự án
LOCK = threading.Lock()
state = {"do": "", "pid": 0, "id": 0, "error": "", "note": "", "at": 0.0}  # một việc nặng mỗi lúc


class Person(BaseModel):
    model: int
    start: acting.Spot = "center"
    end: acting.Spot = "center"
    action: acting.Action = "talk"
    height: float = Field(1.6, ge=.3, le=8)


class Take(BaseModel):
    cast: list[Person] = Field(min_length=1, max_length=3)
    speaker: int = Field(0, ge=-1, le=2)  # thứ tự trong cast, -1 là người kể
    text: str = Field("", max_length=300)
    camera: acting.Camera = "medium"
    kind: Literal["underwater", "outdoor", "studio"] = "outdoor"
    light: Literal["day", "dusk", "night"] = "day"
    scenery: bool = False
    tall: bool = True
    lang: str = ""


class Body(BaseModel):
    front: int = Field(ge=0, le=3)
    body: acting.BODIES
    waist: float = Field(ge=.02, le=.9)
    neck: float = Field(ge=.1, le=.97)
    neckX: float = Field(ge=-1, le=1)
    head: float = Field(ge=.03, le=.6)
    eyes: list[float] = Field(max_length=8)
    mouth: list[float] = Field(max_length=3)


class Sound(BaseModel):
    lang: str
    id: str = Field("", max_length=80)  # '' là để YouTool tự chọn
    pitch: float = Field(1, ge=.7, le=1.5)
    text: str = Field("", max_length=200)


def _one(pid, xid) -> dict:
    x = db.one("SELECT * FROM files WHERE id=? AND project_id=? AND kind='model'", xid, project.get(pid)["id"])
    if not x:
        raise ValueError("Dự án không có mô hình này")
    return x


def _langs(pid) -> list[str]:
    from . import engine
    d = engine.desk(pid=pid)
    return list(dict.fromkeys([engine.main_lang(d), *engine.cfg(d, "languages")]))


def _lang(pid, lang) -> str:
    if lang and lang not in config.LANGS:
        raise ValueError("Không có ngôn ngữ này")
    return lang or _langs(pid)[0]


def _takes(pid) -> Path:
    d = project.folder(pid) / "quay-thu"
    d.mkdir(exist_ok=True)
    return d


def public(pid) -> dict:
    p = project.get(pid)
    voices, items = db.loads(p["settings"], {}).get("giong", {}), []
    for x in db.q("SELECT * FROM files WHERE project_id=? AND kind='model' AND state='done' AND role IN('character','creature') ORDER BY role='creature',edited DESC,use DESC,rank=0,rank,rel LIMIT 200", pid):
        rig, size = db.loads(x["rig"], {}), local.sides_size(x)
        items.append({"id": x["id"], "name": x["name"] or local._stem(x["rel"]), "what": x["what"], "role": x["role"], "v": f"{int(x['mtime']) + x['turn']}{local._film(x)[:6]}", "shot": local._shot(pid, x["id"]).exists(),
                      "rig": rig if "mouth" in rig else None, "size": size, "film": {k: film.of(x).get(k) for k in ("glb", "on", "asked", "error")}, "voices": {k: v[str(x["id"])] for k, v in voices.items() if str(x["id"]) in v}})
    takes = [{"at": int(f.stem), **db.loads(f.read_text(encoding="utf-8"), {})} for f in sorted(_takes(pid).glob("*.json"), reverse=True) if f.with_suffix(".mp4").exists()]
    return {"items": items, "langs": _langs(pid), "sets": len(acting.sets(pid)), "takes": takes, "voice": bool(config.get("elevenlabs_key")), "blender": bool(shutil.which("blender")), "unity": acting.can_act(),
            "film": film.public(pid), "busy": {**state} if state["pid"] == pid else {"do": "khac" if state["do"] else "", "error": ""}}


def _start(do, pid, xid, fn):
    """Blender, Unity and the AI take from seconds to minutes, so the page asks again instead of waiting."""
    with LOCK:
        if state["do"]:
            raise ValueError("YouTool đang làm một việc khác với nhân vật, hãy đợi xong")
        state.update(do=do, pid=pid, id=xid, error="", note="", at=time.time())

    def go():
        err = note = ""
        try:
            note = fn() or ""
        except (ValueError, OSError, KeyError, ai.AIError, ai.CapReached, voice.VoiceError, gen.GenError, media.RenderError, unity.UnityError, stage.StageError, httpx.HTTPError) as e:
            err = str(e) or type(e).__name__
        except Exception as e:  # không để trang chờ mãi
            err = f"{type(e).__name__}: {e}"[:300]
        if err:
            db.log(f"Nhân vật: {err}", "error")
        state.update(do="", error=err, note=note)
    threading.Thread(target=go, daemon=True).start()


def mark(pid, xid, is_actor: bool):
    """The owner says what is a character, without waiting for the AI to get to it."""
    x = _one(pid, xid)
    db.update("files", xid, role="character" if is_actor else "prop", edited=1, use=max(x["use"], 4) if is_actor else x["use"], **({"state": "done", "name": x["name"] or local._stem(x["rel"])} if is_actor else {}))


def look(pid, xid):
    """Take the straight-on pictures the owner marks a face on. No AI."""
    x = _one(pid, xid)
    _start("chup", pid, xid, lambda: local.sides(x) and "")


def read(pid, xid):
    _one(pid, xid)
    def go():
        r = acting.rig(pid, xid, again=True)
        return "" if r["eyes"] else "AI không thấy rõ hai mắt. Bạn có thể tự đặt mắt và miệng."
    _start("doc", pid, xid, go)


def shape(pid, xid, b: Body):
    x = _one(pid, xid)
    size = local.sides_size(x)
    if not size:
        raise ValueError("Hãy chụp nhân vật trước")
    if len(b.eyes) not in (0, 8) or len(b.mouth) not in (0, 3) or any(abs(v) > 2 for v in b.eyes + b.mouth) or b.eyes and min(b.eyes[2], b.eyes[3], b.eyes[6], b.eyes[7]) <= 0:
        raise ValueError("Vị trí mắt hoặc miệng chưa đúng")
    if b.neck < b.waist + .05:
        raise ValueError("Cổ phải nằm trên eo")
    w, h, d = size
    r = {**b.model_dump(), "size": [d, h, w] if b.front % 2 else [w, h, d]}
    db.update("files", xid, rig=json.dumps({k: [round(a, 4) for a in v] if isinstance(v, list) else round(v, 4) if isinstance(v, float) else v for k, v in r.items()}), turn=b.front * 90)


def side(pid, xid, i: int) -> Path:
    return local.sides_path(_one(pid, xid), i)


def set_voice(pid, xid, b: Sound):
    _one(pid, xid)
    lang = _lang(pid, b.lang)
    s = db.loads(project.get(pid)["settings"], {})
    mine = s.setdefault("giong", {}).setdefault(lang, {})
    if b.id:
        mine[str(xid)] = {"id": b.id, "pitch": round(b.pitch, 3)}
    else:
        mine.pop(str(xid), None)
    db.update("projects", pid, settings=json.dumps(s, ensure_ascii=False))


def say(pid, xid, b: Sound) -> str:
    """A spoken sample. The same words in the same voice are only paid for once."""
    _one(pid, xid)
    lang, text = _lang(pid, b.lang), b.text.strip()
    if not text:
        raise ValueError("Hãy nhập một câu để nghe thử")
    if not config.get("elevenlabs_key"):
        raise ValueError("Chưa nhập ElevenLabs API key")
    who = {"id": b.id or voice.voice_for(lang), "pitch": b.pitch}
    name = hashlib.sha256(json.dumps([text, lang, who, config.get("elevenlabs_model")]).encode()).hexdigest()[:20]
    voice.speak(text, lang, _takes(pid) / f"giong-{name}.mp3", who=who)
    return name


def sample(pid, name) -> Path:
    if not name.isalnum():
        raise ValueError("Không có đoạn này")
    return _takes(project.get(pid)["id"]) / f"giong-{name}.mp3"


def clip(pid, at: int) -> Path:
    return _takes(project.get(pid)["id"]) / f"{at}.mp4"


def scene(pid, t: Take) -> dict:
    """One trial shot, written the way a story's scene is."""
    who = {a["id"]: a["name"] or local._stem(a["rel"]) for a in acting.actors(pid)}
    if any(c.model not in who for c in t.cast):
        raise ValueError("Hãy chọn nhân vật cho cảnh")
    names = [who[c.model] + (f" {i + 1}" if [x.model for x in t.cast].count(c.model) > 1 else "") for i, c in enumerate(t.cast)]
    speaker = t.speaker if t.text.strip() and t.speaker < len(t.cast) else -1
    cast = [{"name": n, "model": c.model, "height": c.height, "voice": "woman", "start": c.start, "end": c.end, "actions": [c.action],
             "look_at": "camera" if len(names) == 1 else names[speaker if speaker not in (-1, i) else (i + 1) % len(names)]} for i, (n, c) in enumerate(zip(names, t.cast))]
    sets = acting.sets(pid) if t.scenery else []
    big = [x["id"] for x in sets if x["role"] == "building"][:3]
    place = {"name": "thu", "kind": t.kind, "light": t.light, "pieces": [{"model": n, "spot": s, "size": z} for n, s, z in zip(big, ("back", "far_left", "far_right"), (8, 9, 9))],
             "scatter": [x["id"] for x in sets if x["role"] == "prop"][:4]}
    said = names[speaker] if speaker >= 0 else ""
    return {"narration": t.text.strip(), "visual": "act", "act": {"place": place, "cast": cast, "camera": t.camera, "focus": said or (names[0] if t.camera in ("close", "medium", "follow") else ""), "speaker": said, "pause": .6, "n": 0}}


def shoot(pid, t: Take):
    sc, lang = scene(pid, t), _lang(pid, t.lang)
    if not acting.can_act():
        raise ValueError("Quay thử cần Unity và Blender. Mở Cài đặt > Dựng hình để cài")

    def go():
        at, note = int(time.time() * 1000), ""
        work = _takes(pid) / f"tam-{at}"
        work.mkdir()
        try:
            unity.last.update(error="", at=0.0)  # chủ kênh bấm thì thử lại ngay
            aud, caps, text = work / "a.mp3", [], sc["narration"]
            if text and config.get("elevenlabs_key"):
                who = sc["act"]["cast"][t.speaker]["model"] if sc["act"]["speaker"] else None
                own = db.loads(project.get(pid)["settings"], {}).get("giong", {}).get(lang, {}).get(str(who))
                caps = voice.speak(text, lang, aud, who=own)
                if who and not own:
                    note = "Nhân vật này chưa có giọng riêng nên cảnh thử dùng giọng người kể."
            else:
                media.ff("-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", max(3.5, min(12, len(text) / 14)), aud)
                note = "Chưa có ElevenLabs API key nên cảnh thử không có tiếng và miệng không cử động." if text else ""
            size = (540, 960) if t.tall else (960, 540)
            spec = media.act_shots({"scenes": [sc]}, [(aud, caps)], size, pid, work)[0]
            media.act_clips([spec])
            secs, out = voice.duration(aud) + .35 + sc["act"]["pause"], work / "x.mp4"
            media.ff("-i", media.act_cache(spec), "-i", aud, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", "aresample=48000,apad", "-c:a", "aac", "-b:a", "160k", "-t", f"{secs:.3f}", "-movflags", "+faststart", out)
            out.replace(_takes(pid) / f"{at}.mp4")
            (_takes(pid) / f"{at}.json").write_text(json.dumps({"take": t.model_dump(), "who": ", ".join(c["name"] for c in sc["act"]["cast"])}, ensure_ascii=False), encoding="utf-8")
            for f in sorted(_takes(pid).glob("*.json"), reverse=True)[KEEP:]:
                f.with_suffix(".mp4").unlink(missing_ok=True)
                f.unlink()
            return note
        finally:
            shutil.rmtree(work, ignore_errors=True)
    _start("quay", pid, 0, go)


def sweep():
    """Spoken samples nobody has asked for lately, and trial shots cut off half way."""
    old = time.time() - 14 * 86400
    for f in (db.DATA / "projects").glob("*/quay-thu/*"):
        if f.name.startswith("giong-") and f.stat().st_mtime < old:
            f.unlink(missing_ok=True)
        elif f.name.startswith("tam-") and f.stat().st_mtime < time.time() - 86400:
            shutil.rmtree(f, ignore_errors=True)
