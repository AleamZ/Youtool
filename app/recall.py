"""What a chat message needs to carry: the parts that matter for the question in full, the rest as a table of contents the AI can look up."""
import json
import math

from . import db, engine, local, phases

NOTES, ASSETS, MODELS, PLAN, STRATEGY = 6000, 2500, 1500, 3500, 2000  # ký tự; phần nào vừa mức này thì gửi nguyên
PAGE = 14000  # một lần tra
OF = {"image": "ảnh", "clip": "clip"}
size = lambda x: len(json.dumps(x, ensure_ascii=False))
cut = lambda s, n: s if len(s) <= n else s[:n].rstrip() + "…"


def rank(items: list[tuple[str, str]], ask: str) -> list[int]:
    """Indexes of the (title, text) pairs that talk about the question, best first. A word found everywhere counts for nothing."""
    want = set(local._words(ask))
    seen = [(want & set(local._words(a)), want & set(local._words(b))) for a, b in items]
    worth = {w: math.log((len(items) + 1) / (1 + sum(w in a or w in b for a, b in seen))) for w in want}
    score = [sum(3 * worth[w] for w in a) + sum(worth[w] for w in b) for a, b in seen]
    best = max(score, default=0)
    return sorted((i for i, s in enumerate(score) if s > 0 and s >= best / 4), key=lambda i: -score[i])


def _fill(items: list[dict], order: list[int], room: int) -> set[int]:
    took = set()
    for i in order:
        if (n := size(items[i])) <= room:
            took.add(i)
            room -= n
    return took


def _notes(pid) -> list[dict]:
    who = {"ai": "AI nghiên cứu", "file": "tài liệu nội bộ"}
    return [{"so": n["id"], "ten": n["title"], "tu": who.get(n["source"], "chủ kênh"), "noi_dung": n["text"]} for n in
            db.q("SELECT id,title,source,text FROM notes WHERE project_id=? ORDER BY CASE source WHEN 'user' THEN 0 WHEN 'file' THEN 1 ELSE 2 END, id DESC", pid)]


def _assets(pid) -> list[dict]:
    return [{"so": a["id"], "loai": OF[a["kind"]], "ten": a["name"], "noi_dung": a["note"], **({"dai_giay": round(a["duration"])} if a["duration"] else {})} for a in engine.assets(pid)]


def notes(pid, ask: str) -> dict:
    all_ = _notes(pid)
    if size(all_) <= NOTES:
        return {"kien_thuc": all_}
    order = rank([(n["ten"], n["noi_dung"]) for n in all_], ask)
    order += [i for i, n in enumerate(all_) if n["tu"] == "chủ kênh" and i not in order]  # lời chủ kênh luôn được ưu tiên phần còn chỗ
    full = _fill(all_, order, NOTES)
    return {"kien_thuc": [all_[i] for i in sorted(full)],
            "kien_thuc_khac": [f"{n['so']}. {n['ten']} ({n['tu']}): {cut(' '.join(n['noi_dung'][:200].split()), 70)}" for i, n in enumerate(all_) if i not in full]}


def assets(pid, ask: str) -> dict:
    all_ = _assets(pid)
    if size(all_) <= ASSETS:
        return {"tu_lieu": all_}
    full = _fill(all_, rank([(a["ten"], a["noi_dung"]) for a in all_], ask), ASSETS)
    rest = [a for i, a in enumerate(all_) if i not in full]
    return {"tu_lieu": [all_[i] for i in sorted(full)], "tu_lieu_khac": {"so_luong": {k: n for k in OF.values() if (n := sum(a["loai"] == k for a in rest))}, "ten": cut("; ".join(f"{a['so']} {cut(a['ten'], 30)}" for a in rest), 1500)}}


def models(pid, all_: list[dict], ask: str) -> dict:
    if size(all_) <= MODELS:
        return {"mo_hinh_3d_trong_san_pham": all_} if all_ else {}
    full = _fill(all_, rank([(m["ten"], m["la_gi"]) for m in all_], ask), MODELS)
    n = db.one("SELECT COUNT(*) n FROM files WHERE project_id=? AND kind='model' AND state IN('seen','done')", pid)["n"]
    return {"mo_hinh_3d_trong_san_pham": [all_[i] for i in sorted(full)], "mo_hinh_3d_khac": f"Còn {n - len(full)} mô hình đã xem, tìm bằng file_find với key = model"}


def plan(all_: list[dict]) -> list[dict]:
    """Every phase and step with its number and state; the details only where work is going on."""
    if size(all_) <= PLAN:
        return all_
    out = []
    for f in all_:
        live = f["tinh_trang"] == "running"
        out.append({"phase": f["phase"], "ten": f["ten"], "moc": f["moc"] if live else cut(f["moc"], 100), "tinh_trang": f["tinh_trang"],
                    "cac_buoc": [{"buoc": s["buoc"], "loai": s["loai"], "ten": s["ten"], "tinh_trang": s["tinh_trang"], **({"video": s["video"]} if s["video"] else {}),
                                  **({"chi_tiet": cut(s["chi_tiet"], 120)} if live and s["tinh_trang"] != "done" else {}),
                                  **({"dang_o": cut(s["dang_o"], 100)} if s["dang_o"] and s["tinh_trang"] not in ("done", "todo") else {})} for s in f["cac_buoc"]]})
    return out


def strategy(s: dict) -> dict:
    if size(s) <= STRATEGY:
        return s
    return {"name": s.get("name"), **{k: cut(s.get(k) or "", 300) for k in ("audience", "positioning", "format_mix")}, **{k: [cut(x, 160) for x in s.get(k) or []] for k in ("pillars", "phases")}}


def trim(status: dict, pid, ask: str) -> dict:
    """get_status made small enough to send with every chat message. Whatever is left out is named, so the AI knows to look it up."""
    out = dict(status)
    if out.get("chien_dich"):
        out["chien_dich"] = {**out["chien_dich"], "strategy": strategy(out["chien_dich"]["strategy"])}
    if "ke_hoach" in out:
        out["ke_hoach"] = plan(out["ke_hoach"])
    if pid and out.get("du_an"):
        d = dict(out["du_an"])
        for k in ("kien_thuc", "tu_lieu"):
            d.pop(k, None)
        out["du_an"] = d | models(pid, d.pop("mo_hinh_3d_trong_san_pham", []), ask) | assets(pid, ask) | notes(pid, ask)
    return out


def look(ch, key: str, n: int, text: str, start: int = 0) -> str:
    """The `look_up` action: the whole of one thing, or what matches the words."""
    pid, key = engine.pkey(ch), key.strip().lower()
    if key == "chien_luoc":
        return json.dumps((engine.campaign(ch) or {}).get("strategy") or "Chưa có chiến lược", ensure_ascii=False)[:PAGE]
    if not pid:
        raise ValueError("Phần này chỉ có trong một dự án. Nhắc dự án bằng @ hoặc mở dự án đó")
    if key == "ke_hoach":
        found = [f for f in phases.outline(pid, PAGE) if not n or f["phase"] == n]
        t = json.dumps(found, ensure_ascii=False)
        return page(t, start) if found else "Không có phase này"
    if key not in ("kien_thuc", "tu_lieu"):
        raise ValueError("key là kien_thuc, tu_lieu, ke_hoach hoặc chien_luoc")
    all_ = (_notes if key == "kien_thuc" else _assets)(pid)
    if n:
        one = next((x for x in all_ if x["so"] == n), None)
        if not one:
            raise ValueError("Dự án này không có mục đó")
        return json.dumps({**one, "noi_dung": one["noi_dung"][start:start + PAGE], **({"doc_tiep_tu": start + PAGE} if len(one["noi_dung"]) > start + PAGE else {})}, ensure_ascii=False)
    if text.strip():
        all_ = [all_[i] for i in rank([(x["ten"], x["noi_dung"]) for x in all_], text)]
        if key == "kien_thuc":  # tìm thì xem đoạn đầu trước, cần cả bài thì đọc theo số
            all_ = [{**x, "noi_dung": cut(x["noi_dung"], 1500)} for x in all_[:8]]
    return page(json.dumps(all_, ensure_ascii=False), start) if all_ else "Không có mục nào khớp"


def page(t: str, start: int) -> str:
    return t[start:start + PAGE] + (f"\n(còn nữa, đọc tiếp với value = {start + PAGE})" if len(t) > start + PAGE else "")
