"""Characters made for films. A game's models are reduced so the game runs light, so a film gets its own detailed version of each
character, sculpted by Meshy from pictures of the game's one. The game's files are only ever read."""
import json

from . import acting, comic, config, db, gen, local

CREDITS = 35  # Meshy: hình chi tiết 2K cộng màu 4K, theo bảng giá của họ
WAIT = 45


class NotYet(gen.GenError):
    """Meshy is still working; look again a little later. Not a failure."""
    wait = WAIT
    quiet = True


def of(x) -> dict:
    """{glb: the finished file, on: used in films, asked: ordered, n: which attempt, game / mine: face and turn of each version, error}"""
    return db.loads(x["film"], {})


def _keep(x, f, **k):
    db.update("files", x["id"], film=json.dumps(f), **k)


def _row(pid, xid) -> dict:
    x = db.one("SELECT * FROM files WHERE id=? AND project_id=? AND kind='model'", xid, pid)
    if not x:
        raise ValueError("Dự án không có mô hình này")
    return x


def wanted(pid) -> list[int]:
    """Who plays in films still to be made and has no film version yet, busiest first."""
    n = {}
    for v in db.q("SELECT script FROM videos WHERE project_id=? AND script IS NOT NULL AND demo=0 AND status NOT IN('published','cancelled')", pid):
        for sc in db.loads(v["script"], {}).get("main", {}).get("scenes", []):
            for c in (sc.get("act") or {}).get("cast", []):
                n[c["model"]] = n.get(c["model"], 0) + 1
    rows = {x["id"]: of(x) for x in db.q("SELECT id,film FROM files WHERE project_id=? AND kind='model'", pid)}
    return sorted((i for i in n if i in rows and not rows[i].get("glb")), key=lambda i: -n[i])


def public(pid) -> dict:
    return {"key": bool(config.get("meshy_key")), "credits": CREDITS, "need": [i for i in wanted(pid) if not of(_row(pid, i)).get("asked")]}


def order(pid, ids):
    """The owner agreed to pay for these. Each is ordered once; asking again for a finished one makes a new version."""
    if not config.get("meshy_key"):
        raise ValueError("Cần Meshy API key. Mở Cài đặt > Dựng hình > Meshy để nhập")
    rows = [_row(pid, i) for i in dict.fromkeys(ids)]
    for x in rows:
        f = of(x)
        if not f.get("asked"):
            # đơn hỏng hoặc bị ngắt thì dùng lại số cũ, để nhận lại mô hình đã trả tiền
            _keep(x, {**f, "asked": True, "error": "", "n": f.get("n", 0) + bool(f.get("glb"))})
        db.hurry("film_model", x["id"])
    db.log(f"Đặt Meshy làm {len(rows)} nhân vật bản đẹp cho phim, khoảng {CREDITS * len(rows)} credit")


def use(pid, xid, on: bool):
    """Switch between the film version and the game's one. Each keeps its own face marks."""
    x = _row(pid, xid)
    f = of(x)
    if not f.get("glb"):
        raise ValueError("Nhân vật này chưa có bản đẹp")
    if bool(f.get("on")) == on:
        return
    now = {"rig": x["rig"], "turn": x["turn"]}
    then = f.get("mine" if on else "game") or {"rig": "", "turn": 0}
    _keep(x, {**f, "on": on, ("game" if on else "mine"): now}, **then)
    _redraw(x)


def _redraw(x):
    """Comics nobody has approved yet are drawn again with the new look."""
    for v in db.q("SELECT id,script FROM videos WHERE project_id=? AND status='scripted' AND comic='wait' AND script IS NOT NULL", x["project_id"]):
        if any(c["model"] == x["id"] for sc in db.loads(v["script"], {})["main"]["scenes"] for c in (sc.get("act") or {}).get("cast", [])):
            comic.forget(v["id"])
            db.enqueue("comic", v["id"])


def make(xid):
    """One step of an order: place it, or look whether it is done. Called again until the character is ready."""
    x = db.one("SELECT * FROM files WHERE id=?", xid)
    if not x or not (f := of(x)).get("asked"):
        return
    try:
        tag = f"{x['id']}-{int(x['mtime'])}-{x['size']}-{f.get('n', 0)}"
        if not gen.ordered(tag):
            if f.get("on"):  # chụp bản của game chứ không chụp bản đẹp cũ
                use(x["project_id"], xid, False)
                x = db.one("SELECT * FROM files WHERE id=?", xid)
                f = of(x)
            front = acting.rig(x["project_id"], xid)["front"]
            x = db.one("SELECT * FROM files WHERE id=?", xid)
            pics = local.portraits(x)
            got = gen.film(tag, pics[front:] + pics[:front])
        else:
            got = gen.film(tag)
        if not got:
            raise NotYet("Meshy đang làm nhân vật bản đẹp")
    except NotYet:
        raise
    except (gen.GenError, ValueError) as e:
        if not getattr(e, "wait", 0):  # hết tiền, key sai, Meshy từ chối: nói rõ cho chủ kênh, không tự đặt lại
            _keep(x, {**of(x), "asked": False, "error": str(e)[:300]})
        raise
    x = db.one("SELECT * FROM files WHERE id=?", xid)
    f = of(x)
    if f.get("on"):
        use(x["project_id"], xid, False)
        x = db.one("SELECT * FROM files WHERE id=?", xid)
        f = of(x)
    _keep(x, {**f, "glb": got.name, "asked": False, "error": "", "on": False, "mine": None})
    use(x["project_id"], xid, True)
    acting.rig(x["project_id"], xid)  # mắt, miệng nằm chỗ khác bản của game nên đọc lại
    db.log(f"Đã có bản đẹp cho phim: {x['name'] or local._stem(x['rel'])}")
