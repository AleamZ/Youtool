"""Posting through a Chrome profile, against a small stand-in for YouTube Studio. The real Studio can differ."""
import io, os, re, threading, time
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image
from playwright.sync_api import sync_playwright

from conftest import Fake  # noqa: F401  (đặt biến môi trường trước khi nạp app)

VID, UC = "abcdefghij1", "UCchrome"
mode, seen = {}, []

DIALOG = """<ytcp-uploads-dialog style="display:block"><input type=file onchange="go()"><div class="error-short"></div>
<div id=form hidden><div id=title-textarea><div id=textbox contenteditable>file</div></div><div id=description-textarea><div id=textbox contenteditable style="white-space:pre-wrap"></div></div>
<input type=file id=file-loader>
<tp-yt-paper-radio-button name=VIDEO_MADE_FOR_KIDS_MFK aria-checked=false onclick=pick(this)>Kids</tp-yt-paper-radio-button>
<tp-yt-paper-radio-button name=VIDEO_MADE_FOR_KIDS_NOT_MFK aria-checked=false onclick=pick(this)>No</tp-yt-paper-radio-button>
<button id=toggle-button onclick="adv.hidden=false">More</button><div id=adv hidden>
<tp-yt-paper-radio-button name=VIDEO_HAS_ALTERED_CONTENT_YES aria-checked=false onclick=pick(this)>Yes</tp-yt-paper-radio-button>
<tp-yt-paper-radio-button name=VIDEO_HAS_ALTERED_CONTENT_NO aria-checked=false onclick=pick(this)>No</tp-yt-paper-radio-button>
<div id=tags-container><input id=text-input></div></div>
<a id=lk>link</a></div>
<div id=vis hidden><tp-yt-paper-radio-button name=PUBLIC aria-checked=false onclick=pick(this)>Public</tp-yt-paper-radio-button><tp-yt-paper-radio-button name=PRIVATE aria-checked=false onclick=pick(this)>Private</tp-yt-paper-radio-button></div>
<span class=progress-label></span><button id=next-button onclick=next()>Next</button><button id=done-button hidden onclick=done()>Done</button></ytcp-uploads-dialog>
<script>const $=s=>document.querySelector(s),mode="MODE",form=$('#form'),adv=$('#adv');let step=0,picked=[],txt;
function pick(e){e.setAttribute('aria-checked','true');picked.push(e.getAttribute('name'))}
function go(){if(mode=='limit'){$('.error-short').textContent='Daily upload limit reached';return}
 form.hidden=false;$('#lk').href="https://youtu.be/VID";let n=0;const t=setInterval(()=>{n+=50;$('.progress-label').textContent=n<=100?'Uploading '+n+'% ...':'Checks complete';if(n>100)clearInterval(t)},300)}
function next(){txt??=[...document.querySelectorAll('#textbox')].map(x=>x.innerText);if(++step==3){form.hidden=true;$('#vis').hidden=false;$('#next-button').hidden=true;$('#done-button').hidden=mode=='stuck'}}
async function done(){if(mode=='warn'){document.body.insertAdjacentHTML('beforeend','<ytcp-prechecks-warning-dialog>We are still checking</ytcp-prechecks-warning-dialog>');return}
 await fetch('/posted',{method:'POST',body:JSON.stringify({title:txt[0],desc:txt[1],tags:$('#text-input').value,picked,thumb:$('#file-loader').files.length,file:$('input[type=file]').files[0].size})});
 $('ytcp-uploads-dialog').style.display='none'}</script>"""
ROWS = """<ytcp-video-row style="display:block"><a href="/video/VID/edit">x</a><div class=tablecell-views>1,234</div><div class=tablecell-comments>5</div><div class=tablecell-likes><div>98.5%</div><div>12 likes</div></div></ytcp-video-row>"""


EXPLORED = """<yta-explore-table-row></yta-explore-table-row><yta-explore-table-row></yta-explore-table-row><script>
const c=(w,a,i,r)=>[["EXTERNAL_VIEWS","9"],["EXTERNAL_WATCH_TIME",w],["AVERAGE_WATCH_TIME",a],["VIDEO_THUMBNAIL_IMPRESSIONS",i],["VIDEO_THUMBNAIL_IMPRESSIONS_VTR",r]].map(([metric,absoluteValue])=>({metric,absoluteValue}));
const r=document.querySelectorAll("yta-explore-table-row");r[0].row={dimensionCell:{id:"ALL"},metricCells:c("1,234.5","0:50","20,000","4.5%")};r[1].row={dimensionCell:{id:"VID"},metricCells:c("12,5","1:02","10.000","6,1 %")}</script>"""


class Studio(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_POST(self):
        import json
        seen.append({"to": mode.get("active", UC), **json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
        self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()

    def do_GET(self):
        path, host = self.path.split("?")[0], self.headers["Host"]
        if path == "/login":  # việc chủ kênh làm trong cửa sổ Chrome thường
            self.send_response(302); self.send_header("Set-Cookie", "in=1; Max-Age=99999"); self.send_header("Location", "/"); self.end_headers(); return
        me = mode.get("active", UC)
        kept = re.search(r"kept=(\w*)", self.headers.get("Cookie", ""))  # như Studio thật: Chrome đang mở cứ quay về kênh cũ, mở lại Chrome mới sang kênh mới
        if kept and mode.get("sticky"): me = kept[1]
        if path == "/switch": mode["active"] = self.path.split("=")[1]; body = "home"
        elif path == "/channel_switcher":
            body = "".join(f"<ytd-account-item-renderer style='display:block' onclick=\"location='/switch?to={u}'\">{t}</ytd-account-item-renderer>" for u, t in mode.get("accounts", []))
        elif not host.startswith("localhost"): body = "Sign in"
        elif "in=1" not in self.headers.get("Cookie", ""):
            self.send_response(302); self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/signin"); self.end_headers(); return
        elif path == "/":
            self.send_response(302); self.send_header("Set-Cookie", f"kept={me}"); self.send_header("Location", f"/channel/{me}" if me else "/none"); self.end_headers(); return
        elif mode.get("m") == "verify": body = "<ytcp-auth-confirmation-dialog>Verify it's you</ytcp-auth-confirmation-dialog>"
        elif path.endswith("/videos/upload") and "d=ud" in self.path: body = DIALOG.replace("VID\"", VID + '"').replace("MODE", mode.get("m", ""))
        elif path.endswith("/videos/upload"): body = ROWS.replace("VID", VID)
        elif path.endswith("/explore"): body = EXPLORED.replace('"VID"', f'"{VID}"') if mode.get("explore") else "empty"
        elif path.endswith("/videos/short"): body = "empty"
        elif mode.get("late"): body = "<div id=entity-name></div><script>setTimeout(()=>document.querySelector('#entity-name').textContent='Hiện sau',900)</script>"
        else: body = f"<div id=entity-name>{dict(mode.get('accounts', [])).get(me, 'Kênh Chrome')}</div><div class=metric-value-big>1.050</div>"
        b = ("<meta charset=utf-8>" + body).encode()
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


srv = ThreadingHTTPServer(("0.0.0.0", 0), Studio)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(YOUTOOL_STUDIO=f"http://localhost:{srv.server_port}", YOUTOOL_YOUTUBE=f"http://localhost:{srv.server_port}", YOUTOOL_CHROME_HEADLESS="1")
from app import config, db, engine, studio, youtube  # noqa: E402
studio.STUDIO, studio.YOUTUBE, studio.HEADLESS, studio.STILL = os.environ["YOUTOOL_STUDIO"], os.environ["YOUTOOL_YOUTUBE"], True, 0.5  # tệp test khác có thể đã nạp studio trước


@pytest.fixture
def chrome(world, monkeypatch):
    with sync_playwright() as p:
        exe = p.chromium.executable_path
    monkeypatch.setenv("YOUTOOL_CHROME", exe if os.path.exists(exe) else "/opt/pw-browsers/chromium")
    monkeypatch.setattr(studio, "SETTLE", 1)
    monkeypatch.setattr(studio, "OFFSITE", 2)
    monkeypatch.setattr(studio, "STEP", 8)
    mode.clear(); seen.clear(); studio.set_status("")
    studio.profile_dir("p1").mkdir(parents=True)


def sign_in():
    """The owner's part: a normal browser on the same folder."""
    with studio.Browser("p1") as b:
        b.page.goto(studio.STUDIO + "/login")
    return youtube.register(UC, "Kênh Chrome", "chrome:p1")["id"]


def video(cid, **script):
    f = db.DATA / "v.mp4"; f.write_bytes(b"x" * 1000)
    t = db.DATA / "t.jpg"; t.write_bytes(b"y")
    v = db.insert("videos", title="A", status="ready", script='{"main":{%s},"tr":{}}' % ('"realistic_ai":true' if script else ""), publish_at=time.time() - 1)
    db.run("INSERT INTO outputs(video_id,language,kind,channel_id,status,title,description,tags,video_path,thumb_path) VALUES(?,?,?,?,?,?,?,?,?,?)",
           v, "vi", "main", cid, "ready", "Tiêu đề <hay>", "Dòng 1\nDòng 2", '["một","hai"]', str(f), str(t))
    return v


def publish():
    engine.tick()
    j = db.one("SELECT * FROM jobs WHERE kind='publish' ORDER BY id DESC")
    if j and j["status"] == "queued": engine.execute(j)
    return db.one("SELECT * FROM jobs WHERE kind='publish' ORDER BY id DESC")


def test_sign_in_window_connects_the_channel(chrome, monkeypatch):
    class Window:  # cửa sổ mà chủ kênh đăng nhập rồi đóng lại
        def wait(self):
            with studio.Browser(self.name) as b:
                if not mode.get("skip"): b.page.goto(studio.STUDIO + "/login")
    def popen(cmd, **k):
        assert not any("remote-debugging" in x or "automation" in x.lower() for x in cmd)
        w = Window(); w.name = cmd[1].rsplit("/", 1)[1]; return w
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(studio, "subprocess", SimpleNamespace(Popen=popen))
    def run(cid=None):
        studio.open_login(cid)
        with pytest.raises(youtube.YTError): studio.open_login()
        for _ in range(300):
            if studio.status["state"] in ("ok", "error"): return studio.status["state"]
            time.sleep(.1)
    mode["skip"] = 1
    assert run() == "error" and "chưa đăng nhập" in studio.status["text"] and not db.one("SELECT 1 FROM channels")
    mode.clear()
    assert run() == "ok", studio.status
    ch = db.one("SELECT * FROM channels")
    assert (ch["yt_id"], ch["title"], ch["token"], ch["is_main"]) == (UC, "Kênh Chrome", "chrome:p1", 1) and not studio.LOCK.locked()


def test_post_and_stats(chrome, monkeypatch):
    cid = sign_in(); vid = video(cid, realistic=True)
    assert publish()["status"] == "done"
    o = db.one("SELECT * FROM outputs")
    assert (o["youtube_id"], o["privacy"], o["upload_url"], o["extras_done"]) == (VID, "public", None, 1)
    assert db.one("SELECT status FROM videos WHERE id=?", vid)["status"] == "published"
    assert len(seen) == 1 and seen[0]["title"] == "Tiêu đề ‹hay›" and seen[0]["desc"] == "Dòng 1\nDòng 2"
    assert seen[0]["picked"] == ["VIDEO_MADE_FOR_KIDS_NOT_MFK", "VIDEO_HAS_ALTERED_CONTENT_YES", "PUBLIC"]
    assert seen[0]["thumb"] == 1 and seen[0]["file"] == 1000 and seen[0]["tags"].startswith("một,hai")
    db.update("outputs", o["id"], duration=124); mode["explore"] = 1
    engine.job_stats(None)
    assert db.one("SELECT watch_hours,ctr,impressions,source FROM stats WHERE scope='channel'") == {"watch_hours": 1234.5, "ctr": 4.5, "impressions": 20000, "source": "studio"}
    p = engine.performance(engine.channel())[0]
    assert (p["impressions"], p["ctr"], p["avg_view"], p["watched"], p["watch_hours"]) == (10000, 6.1, 62, 50, 12.5)
    mode.pop("explore"); engine.job_stats(None)  # lần sau không đọc được thì giữ số đã có, và nói ra
    assert engine.performance(engine.channel())[0]["ctr"] == 6.1 and db.one("SELECT 1 FROM events WHERE text LIKE 'Chưa đọc được CTR%'")
    assert engine.facts(engine.channel())["ctr_phan_tram"] == 4.5
    assert db.one("SELECT views,subscribers FROM stats WHERE scope='channel'") == {"views": 1234, "subscribers": 1050}
    assert db.one("SELECT views,likes,comments FROM stats WHERE scope='video'") == {"views": 1234, "likes": 12, "comments": 5}
    assert "CTR" in engine.plain_report(engine.facts(engine.channel()))
    for src in ("studio", "api"): engine.save_stats("2020-01-01", "video", src, src, {"views": 1})
    monkeypatch.setattr(studio, "stats", lambda c: ({"views": 1}, {})); engine.job_stats(None)
    assert [r["ref"] for r in db.q("SELECT ref FROM stats WHERE day='2020-01-01'")] == ["studio"]


@pytest.mark.parametrize("m", ["stuck", "warn"])
def test_unclear_outcome_never_posts_twice(chrome, m, monkeypatch):
    cid = sign_in(); vid = video(cid); mode["m"] = m
    j = publish()
    v = db.one("SELECT * FROM videos WHERE id=?", vid)
    assert j["status"] == "failed" and v["status"] == "held" and VID in v["error"] and not seen
    assert db.one("SELECT upload_url u FROM outputs")["u"] == "studio:" + VID
    with pytest.raises(youtube.Held): studio.upload(db.one("SELECT * FROM outputs"), {})
    if m == "warn":
        engine.posted_by_hand(vid)
        assert db.one("SELECT youtube_id y FROM outputs")["y"] == VID and db.one("SELECT status s FROM videos")["s"] == "published"
    else:
        mode.clear(); engine.resume_video(vid)
        assert publish()["status"] == "done" and len(seen) == 1


def test_limit_verification_and_wrong_channel(chrome):
    cid = sign_in(); video(cid); mode["m"] = "limit"
    assert publish()["status"] == "queued" and db.one("SELECT upload_url u FROM outputs")["u"] is None
    db.run("DELETE FROM jobs"); mode["m"] = "verify"
    assert publish()["status"] == "failed" and db.one("SELECT status s FROM channels")["s"] == "need_login"
    assert any("Đăng nhập Google lại" in t for t in engine.todo())
    mode.clear(); youtube.register(UC, "Kênh Chrome", "chrome:p1")  # đăng nhập lại thì việc chạy tiếp
    assert publish()["status"] == "done" and len(seen) == 1


def test_one_account_many_channels(chrome, monkeypatch):
    monkeypatch.setattr(studio, "STEP", 3)
    with studio.Browser("p1") as b: b.page.goto(studio.STUDIO + "/login")
    mode["accounts"] = [("UCa", "Kênh A"), ("", "Chưa có kênh"), ("UCb", "Kênh B"), ("UCc", "Kênh C")]
    mode["active"] = "UCa"; mode["sticky"] = True
    with studio.Browser("p1") as b: got = b.channels()
    assert [(g["yt_id"], g["title"]) for g in got] == [("UCa", "Kênh A"), ("UCb", "Kênh B"), ("UCc", "Kênh C")]
    studio.remember("p1", got)
    assert not db.one("SELECT 1 FROM channels") and "3 kênh" in studio.status["text"]  # chủ kênh tự chọn
    studio.pick("UCb"); studio.pick("UCa")
    cid = db.one("SELECT id FROM channels WHERE yt_id='UCb'")["id"]
    video(cid); mode["active"] = "UCc"  # Chrome đang ở kênh khác
    assert publish()["status"] == "done" and [x["to"] for x in seen] == ["UCb"]
    # Tài khoản không còn kênh đó: dừng, không đăng nhầm
    db.run("DELETE FROM outputs"); db.run("DELETE FROM jobs"); v = video(cid)
    mode["accounts"] = mode["accounts"][:1]; mode["active"] = "UCa"
    with pytest.raises(studio.WrongChannel): studio.upload(db.one("SELECT * FROM outputs"), {})
    assert len(seen) == 1 and db.one("SELECT upload_url u FROM outputs")["u"] is None
    assert [c["status"] for c in db.q("SELECT status FROM channels ORDER BY yt_id")] == ["ok", "need_login"]
    studio.signed_out("p1")
    assert not db.one("SELECT 1 FROM channels WHERE status='ok'")
    studio.remember("p1", got)  # một lần đăng nhập nối lại cả hai, không tự thêm kênh C
    assert [c["yt_id"] for c in db.q("SELECT yt_id FROM channels WHERE status='ok' ORDER BY yt_id")] == ["UCa", "UCb"]


def test_channel_name(chrome, monkeypatch):
    cid = sign_in(); mode["late"] = 1
    with studio.Browser("p1") as b: assert b.channels()[0]["title"] == "Hiện sau"  # trang công khai chưa đọc được
    db.update("channels", cid, title=UC)  # bản cũ lưu mã kênh làm tên
    other = youtube.register("UCkhac", "Kênh Chrome", "chrome:p1")["id"]  # Studio từng trả nhầm tên của kênh mở trước đó
    buf = io.BytesIO(); Image.new("RGB", (900, 900), "red").save(buf, "JPEG"); png, asked = buf.getvalue(), []
    page = lambda yt, name, img="https://yt3.googleusercontent.com/a=s900": (f'<meta property="og:title" content="{name}"><meta property="og:url" content="https://www.youtube.com/channel/{yt}">'
                                f'<meta property="og:image" content="{img}">"vanityChannelUrl":"http://www.youtube.com/@b%E1%BA%BFp-{yt[-1]}"')
    pages = {UC: "<html>Trang xin đồng ý cookie</html>", "UCkhac": page(UC, "Nhầm kênh")}
    def get(url, **k):
        asked.append(url); yt = url.rsplit("/", 1)[-1]
        return SimpleNamespace(status_code=200, text=pages.get(yt, ""), content=png)
    monkeypatch.setattr(studio.httpx, "get", get)
    names = lambda: {c["id"]: c["title"] for c in db.q("SELECT id,title FROM channels")}
    studio.name_channels(); assert names() == {cid: UC, other: "Kênh Chrome"}  # không chắc thì giữ nguyên
    pages.update({UC: page(UC, "Bếp &amp; Nhà"), "UCkhac": page("UCkhac", "Game", "https://noi-khac.example/a.png")})
    config.put("chrome_found", [{"yt_id": "UCkhac", "title": "Kênh Chrome", "label": "", "profile": "p1"}])
    studio.name_channels(); assert names() == {cid: "Bếp & Nhà", other: "Game"} and studio.found()[0]["title"] == "Game"
    assert db.one("SELECT handle h FROM channels WHERE id=?", cid)["h"] == "@bếp-" + UC[-1]
    assert Image.open(studio.avatar_file(UC)).size == (176, 176) and not studio.avatar_file("UCkhac").exists() and not any("noi-khac" in u for u in asked)
    with studio.Browser("p1") as b: assert b.channels()[0]["title"] == "Bếp & Nhà"  # mã kênh quyết định, không phải chữ trong Studio


def test_numbers():
    assert [studio.count(x) for x in ("98.5%\n1,012 likes", "1.2K", "1,2 N lượt", "–", "7")] == [1012, None, None, None, 7]
    assert [studio.number(x) for x in ("1,234", "1.234.567", "0", "1.2K", "–", "12.5")] == [1234, 1234567, 0, None, None, None]
    assert [studio.decimal(x) for x in ("1,234.5", "1.234,5", "0.3", "1,234", "x")] == [1234.5, 1234.5, .3, 1234, None]
    assert [studio.percent(x) for x in ("4.5%", "4,5 %", "4.5", "0.045", "–", "100%")] == [4.5, 4.5, None, None, None, 100]
    assert [studio.seconds(x) for x in ("0:42", "1:02:03", "42", "–")] == [42, 3723, None, None]
