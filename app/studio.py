"""Posting through YouTube Studio with a Chrome profile the owner signed in to, instead of the API.

The owner signs in by hand in an ordinary Chrome window that uses a folder of its own. Playwright then opens the same
folder. Nothing here types a password, answers a captcha or hides the automation: when Google asks for anything, the
work stops and the owner is told. All selectors live in S, so a change in Studio is fixed in one place.
"""
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
from PIL import Image

from . import config, db, youtube
from .youtube import Held, NeedLogin, QuotaWait, YTError

STUDIO = os.environ.get("YOUTOOL_STUDIO", "https://studio.youtube.com")
YOUTUBE = os.environ.get("YOUTOOL_YOUTUBE", "https://www.youtube.com")
HEADLESS = os.environ.get("YOUTOOL_CHROME_HEADLESS") == "1"  # chỉ dùng khi kiểm thử
STILL = 0.5 if HEADLESS else 4  # giây địa chỉ Studio phải đứng yên mới tin là đúng kênh
PREFIX = "chrome:"  # channels.token = "chrome:<thư mục profile>" với kênh dùng Chrome
LOCK = threading.Lock()  # mỗi lúc chỉ mở một Chrome
status = {"state": "", "text": ""}  # "", open, checking, trying, ok, error
SETTLE, OFFSITE, STEP = 45, 10, 60  # giây

S = {
    "dialog": "ytcp-uploads-dialog",
    "file": "ytcp-uploads-dialog input[type=file]",
    "title": "#title-textarea #textbox",
    "description": "#description-textarea #textbox",
    "thumb": "input#file-loader",
    "not_kids": 'tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]',
    "kids": 'tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_MFK"]',
    "more": "#toggle-button",
    "altered": 'tp-yt-paper-radio-button[name="VIDEO_HAS_ALTERED_CONTENT_%s"]',
    "tags": "#tags-container #text-input",
    "next": "#next-button",
    "privacy": 'tp-yt-paper-radio-button[name="%s"]',
    "link": 'a[href*="youtu.be/"], a[href*="/shorts/"], a[href*="watch?v="]',
    "progress": ".progress-label, ytcp-video-upload-progress",
    "error": ".error-short, .error-area .error-message",
    "done": "#done-button",
    "warning": "ytcp-prechecks-warning-dialog",
    "verify": 'ytcp-auth-confirmation-dialog, iframe[src*="recaptcha"][src*="bframe"]',
    "channel_name": "#entity-name",
    "account": "ytd-account-item-renderer",
    "row": "ytcp-video-row",
    "next_page": "#navigate-after",
    "subscribers": ".metric-value-big",
    "explore_row": "yta-explore-table-row",
}
# Bảng "Chế độ nâng cao" của YouTube Analytics: mỗi dòng một video, dòng ALL là cả kênh, số liệu từ trước đến nay
EXPLORE = ("/analytics/tab-content/period-lifetime/explore?entity_type=CHANNEL&entity_id={cid}&time_period=lifetime&explore_type=TABLE_AND_CHART"
           "&metric=EXTERNAL_VIEWS&granularity=DAY&t_metrics=EXTERNAL_VIEWS&t_metrics=EXTERNAL_WATCH_TIME&t_metrics=AVERAGE_WATCH_TIME"
           "&t_metrics=VIDEO_THUMBNAIL_IMPRESSIONS&t_metrics=VIDEO_THUMBNAIL_IMPRESSIONS_VTR&dimension=VIDEO&o_column=EXTERNAL_VIEWS"
           "&o_direction=ANALYTICS_ORDER_DIRECTION_DESC")
ROWS = """rows => rows.map(r => r.row).filter(r => r && r.dimensionCell && r.metricCells)
    .map(r => [String(r.dimensionCell.id), Object.fromEntries([...r.metricCells].map(c => [c.metric, String(c.absoluteValue ?? '')]))])"""
ID = re.compile(r"(?:youtu\.be/|/shorts/|[?&]v=|/video/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")


# ---- Chrome và profile ----------------------------------------------------
def find_chrome() -> str:
    env = os.environ
    tries = [env.get("YOUTOOL_CHROME", "")]
    tries += [str(Path(env[k], "Google/Chrome/Application/chrome.exe")) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if env.get(k)]
    tries += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    tries += [shutil.which(x) or "" for x in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")]
    for p in tries:
        if p and Path(p).is_file():
            return p
    raise YTError("Không tìm thấy Google Chrome trên máy đang chạy YouTool. Hãy cài Chrome rồi thử lại.")


def profile_dir(name: str) -> Path:
    return db.DATA / "chrome" / name


def profile_of(cid: int) -> str:
    """The profile folder's name, or '' for a channel connected over the API."""
    ch = db.one("SELECT token FROM channels WHERE id=?", cid)
    return ch["token"][len(PREFIX):] if ch and ch["token"].startswith(PREFIX) else ""


def address(cid: int) -> str:
    """The Google address signed in to this channel's Chrome profile, as Chrome itself noted it."""
    name = profile_of(cid)
    try:
        d = json.loads((profile_dir(name) / "Default" / "Preferences").read_text(encoding="utf-8")) if name else {}
        return ", ".join(str(a["email"]) for a in d.get("account_info") or [] if a.get("email"))
    except (OSError, ValueError, AttributeError, TypeError):
        return ""


def set_status(state: str, text: str = ""):
    status.update(state=state, text=text)


def open_login(cid: int | None = None) -> None:
    """Open ordinary Chrome for the owner. Closing that window is the signal that the sign-in is finished."""
    if status["state"] in ("open", "checking", "trying"):
        raise YTError("Cửa sổ Chrome của YouTool đang mở. Hãy làm xong ở đó trước.")
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise YTError("Máy đang chạy YouTool không có màn hình nên không mở được Chrome để bạn đăng nhập. Hãy chạy YouTool trên máy có màn hình.")
    exe = find_chrome()
    name = (profile_of(cid) if cid else "") or next(iter(_spare()), f"kenh-{int(time.time())}")  # lần trước chưa xong thì làm tiếp
    if not LOCK.acquire(blocking=False):
        raise YTError("YouTool đang dùng Chrome để đăng video. Hãy thử lại sau ít phút.")
    try:
        d = profile_dir(name)
        d.mkdir(parents=True, exist_ok=True)
        # Hai cờ cuối khớp với cách Playwright đọc cookie trên Linux và macOS
        proc = subprocess.Popen([exe, f"--user-data-dir={d}", "--no-first-run", "--no-default-browser-check", "--disable-background-mode",
                                 "--password-store=basic", "--use-mock-keychain", STUDIO])
        set_status("open")
        threading.Thread(target=_after_login, args=(proc, name), daemon=True).start()
    except BaseException:
        LOCK.release()
        raise


def _after_login(proc, name):
    try:
        try:
            proc.wait()
            set_status("checking")
            time.sleep(1)  # Chrome nhả khóa thư mục profile
            with Browser(name) as b:
                got = b.channels()
        finally:
            LOCK.release()
        remember(name, got)
    except Exception as e:
        _failed(e)


def _failed(e):
    set_status("error", str(e) if isinstance(e, YTError) else f"Không mở lại được profile Chrome: {type(e).__name__}: {str(e)[:200]}")
    db.log(status["text"], "error")


def found() -> list[dict]:
    """Every channel seen in the signed-in accounts: profile, yt_id, title, label (its text in YouTube's channel list)."""
    return config.get("chrome_found") or []


def remember(name: str, got: list[dict]) -> None:
    """Keep the list for the owner to choose from. Only an account with a single channel is connected without asking."""
    have = {c["yt_id"]: c for c in db.q("SELECT yt_id,token,status FROM channels")}
    lost = [c["title"] for c in db.q("SELECT title,yt_id FROM channels WHERE token=?", PREFIX + name) if c["yt_id"] not in {g["yt_id"] for g in got}]
    first = not any(c["token"] == PREFIX + name for c in have.values())
    linked = []
    for g in got:
        old = have.get(g["yt_id"])
        if (old and (old["token"] == PREFIX + name or old["status"] != "ok")) or (not old and first and len(got) == 1):
            youtube.register(g["yt_id"], g["title"], PREFIX + name)
            linked.append(g["title"])
    for x in _spare():  # không để lại phiên Google thừa trên máy
        if x != name:
            shutil.rmtree(profile_dir(x), ignore_errors=True)
    config.put("chrome_found", [f for f in found() if f["profile"] != name and profile_dir(f["profile"]).exists()] + [{**g, "profile": name} for g in got])
    if lost:
        set_status("error", f"Tài khoản vừa đăng nhập không có kênh {', '.join(lost)}. Hãy đăng nhập đúng Gmail của kênh đó.")
    elif len(got) == 1:
        set_status("ok", f"Đã kết nối kênh {got[0]['title']}" if linked else f"Tìm thấy kênh {got[0]['title']}")
    else:
        set_status("ok", f"Tìm thấy {len(got)} kênh trong tài khoản này. Chọn kênh bạn muốn giao cho AI.")
    threading.Thread(target=name_channels, daemon=True).start()  # tên, @ và ảnh của các kênh vừa thấy
    from . import engine
    engine.kick()


def pick(yt_id: str) -> None:
    f = next((f for f in found() if f["yt_id"] == yt_id), None)
    if not f:
        raise YTError("Không còn thấy kênh này. Hãy tìm lại kênh.")
    youtube.register(yt_id, f["title"], PREFIX + f["profile"])


def rescan(cid: int) -> None:
    """Look again for channels, for example after the owner created a new one."""
    name = profile_of(cid)
    if not name:
        raise YTError("Kênh này không dùng profile Chrome")
    if status["state"] in ("open", "checking", "trying") or not LOCK.acquire(blocking=False):
        raise YTError("Chrome của YouTool đang bận. Hãy thử lại sau ít phút.")
    set_status("checking")

    def go():
        try:
            try:
                with Browser(name) as b:
                    got = b.channels()
            except NeedLogin:
                signed_out(name)
                raise
            finally:
                LOCK.release()
            remember(name, got)
        except Exception as e:
            _failed(e)
    threading.Thread(target=go, daemon=True).start()


def signed_out(name: str) -> None:
    db.run("UPDATE channels SET status='need_login' WHERE token=?", PREFIX + name)  # cả tài khoản mất phiên, không riêng một kênh


def _spare() -> list[str]:
    """Profile folders no channel uses: a sign-in that was not finished, or one replaced by a newer folder."""
    used = {c["token"][len(PREFIX):] for c in db.q("SELECT token FROM channels WHERE token LIKE ?", PREFIX + "%")}
    root = db.DATA / "chrome"
    return sorted(d.name for d in root.iterdir() if d.is_dir() and d.name not in used) if root.exists() else []


def avatar_file(yt_id: str) -> Path:
    return db.DATA / "avatars" / f"{yt_id}.img"


def public_page(yt_id: str) -> dict:
    """Name, handle and picture address on the channel's own public page, which needs no sign-in. {} when it can't be read.
    The page is asked for by channel id, so unlike the name shown in Studio it can't belong to the channel that was open before."""
    try:
        r = httpx.get(f"{YOUTUBE}/channel/{yt_id}", timeout=20, follow_redirects=True, headers={"Accept-Language": "vi,en;q=0.8"})
    except httpx.HTTPError:
        return {}
    meta = {k: html.unescape(v).strip() for k, v in re.findall(r'<meta property="og:(title|image|url)" content="([^"]+)"', r.text)} if r.status_code == 200 else {}
    about = meta.get("url") or next(iter(re.findall(r'<link rel="canonical" href="([^"]+)"', r.text)), "")
    if not meta.get("title") or yt_id not in about:
        return {}
    h = re.search(r'"(?:vanityChannelUrl|canonicalBaseUrl)":"[^"]*?/(@[^"/?]+)"', r.text)
    return {"title": meta["title"], "handle": unquote(h[1]) if h else "", "image": meta.get("image", "")}


def save_avatar(yt_id: str, url: str) -> None:
    """Keep a copy, so the dashboard never loads anything from outside."""
    u = urlparse(url)
    if u.scheme != "https" or not re.search(r"(^|\.)(googleusercontent|ggpht)\.com$", u.hostname or ""):
        return
    try:
        r = httpx.get(url, timeout=20)
        if r.status_code != 200 or len(r.content) > 5 << 20:
            return
        im = Image.open(io.BytesIO(r.content)).convert("RGB")
        im.thumbnail((176, 176))
    except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError):
        return  # giữ ảnh cũ
    f = avatar_file(yt_id)
    f.parent.mkdir(exist_ok=True)
    im.save(f.with_suffix(".tmp"), "PNG")
    f.with_suffix(".tmp").replace(f)


def name_channels() -> None:
    """Match every known channel id with its real name, handle and picture."""
    seen = {}
    for yt_id in dict.fromkeys([c["yt_id"] for c in db.q("SELECT yt_id FROM channels ORDER BY id")] + [f["yt_id"] for f in found()]):
        if p := public_page(yt_id):
            seen[yt_id] = p
            db.run("UPDATE channels SET title=?,handle=? WHERE yt_id=?", p["title"], p["handle"], yt_id)
            save_avatar(yt_id, p["image"])
    if seen:
        config.put("chrome_found", [{**f, **{k: seen[f["yt_id"]][k] for k in ("title", "handle")}} if f["yt_id"] in seen else f for f in found()])


class Browser:
    """One Chrome window on one profile, driven by Playwright. The caller holds LOCK."""

    def __init__(self, name: str):
        self.name, self.pw, self.ctx = name, None, None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        try:
            self._open()
        except BaseException:
            self.__exit__()
            raise
        return self

    def _open(self):
        root = hasattr(os, "geteuid") and os.geteuid() == 0
        self.ctx = self.pw.chromium.launch_persistent_context(str(profile_dir(self.name)), executable_path=find_chrome(), headless=HEADLESS,
                                                              chromium_sandbox=not root, viewport={"width": 1360, "height": 900})
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()

    def reopen(self):
        self.ctx.close()
        self.ctx = None
        self._open()

    def __exit__(self, *_):
        try:
            if self.ctx:
                self.ctx.close()
        finally:
            self.pw.stop()

    def snap(self) -> str:
        p = db.DATA / "chrome-loi.png"
        try:
            self.page.screenshot(path=str(p))
            return f" Ảnh màn hình lúc đó: {p}"
        except Exception:
            return ""

    def text(self, sel: str) -> str:
        loc = self.page.locator(sel).first
        try:
            return loc.inner_text(timeout=3000).strip() if loc.count() else ""
        except Exception:
            return ""

    def guard(self):
        """Google wants the owner in person: stop, never work around it."""
        if self.page.locator(S["verify"]).filter(visible=True).count():
            raise NeedLogin("Google yêu cầu xác minh lại. Hãy bấm Đăng nhập lại và tự làm bước đó trong Chrome.")

    def enter(self, path: str = "", still: float = 0) -> str:
        """Open Studio and return the channel id in its address, or say that the owner has to sign in.
        still: seconds the address has to stay the same, because Studio can reload itself onto another channel."""
        for last in (False, True):
            try:
                self.page.goto(STUDIO + path, wait_until="domcontentloaded", timeout=60_000 if last else 30_000)
                break
            except Exception as e:  # Studio tự tải lại đúng lúc này thì lần mở của mình bị bỏ rơi, mở lại là được
                if last or "Timeout" not in str(e):
                    raise
        end, off, seen, since = time.time() + STEP + still, None, None, 0.0
        while time.time() < end:
            self.guard()
            u = urlparse(self.page.url)
            if u.netloc == urlparse(STUDIO).netloc:
                off = None
                if m := re.match(r"/channel/(UC[\w-]+)", u.path):
                    if m[1] != seen:
                        seen, since = m[1], time.time()
                    if time.time() - since >= still:
                        return m[1]
            else:
                off = off or time.time()  # đi ngang trang đăng nhập rồi quay lại là bình thường
                if time.time() - off > OFFSITE:
                    break
            self.page.wait_for_timeout(500)
        raise NeedLogin("Profile Chrome chưa đăng nhập YouTube hoặc chưa chọn kênh. Hãy bấm đăng nhập, vào tới trang YouTube Studio của kênh rồi mới đóng cửa sổ.")


    def title(self, yt_id: str) -> str:
        """The public page decides. Studio changes its address before it shows the name, so its own name is only the second choice."""
        if p := public_page(yt_id):
            return p["title"]
        end = time.time() + STEP / 4
        while not (n := self.text(S["channel_name"])) and time.time() < end:
            self.page.wait_for_timeout(300)
        return n or yt_id

    def switcher(self) -> list[str]:
        """YouTube's own list of the account's channels, one text per channel."""
        self.page.goto(YOUTUBE + "/channel_switcher", wait_until="domcontentloaded", timeout=60_000)
        items = self.page.locator(S["account"]).filter(visible=True)
        try:
            items.first.wait_for(timeout=STEP * 500)
        except Exception:
            self.guard()
            return []
        self.page.wait_for_timeout(1000)
        return [" ".join(t.split()) for t in items.all_inner_texts()]

    def switch(self, n: int) -> str:
        """Pick one entry, then ask Studio which channel is really active. '' when that entry has no channel.
        An open Chrome keeps falling back to the channel it had, and only a fresh one starts on the new channel."""
        self.page.locator(S["account"]).filter(visible=True).nth(n).click(timeout=10_000)
        self.page.wait_for_timeout(3000 if not HEADLESS else 300)
        self.reopen()
        try:
            return self.enter(still=STILL)
        except NeedLogin:
            self.guard()
            return ""

    def channels(self) -> list[dict]:
        here = self.enter(still=STILL)
        out = {here: {"yt_id": here, "title": self.title(here), "label": ""}}
        for n in range(min(len(self.switcher()), 50)):
            labels = self.switcher()
            if n < len(labels) and (yt_id := self.switch(n)):
                out[yt_id] = {"yt_id": yt_id, "title": self.title(yt_id), "label": labels[n]}
        return list(out.values())

    def be(self, yt_id: str, title: str) -> None:
        """Make this channel the active one. Studio's start page decides, because an address alone proves nothing."""
        if self.enter(still=STILL) == yt_id:
            return
        label = next((f["label"] for f in found() if f["yt_id"] == yt_id), "")
        labels = self.switcher() or self.switcher()
        if not labels:
            raise YTError("YouTube chưa hiện danh sách kênh để chuyển, YouTool sẽ thử lại")
        for n in sorted(range(len(labels)), key=lambda n: labels[n] != label and title not in labels[n]):
            if len(self.switcher()) > n and self.switch(n) == yt_id:
                return
        raise WrongChannel(f"Không chuyển được Chrome sang đúng kênh {title}, nên YouTool chưa đăng gì. Hãy đăng nhập lại đúng tài khoản của kênh.")


class WrongChannel(NeedLogin):
    pass


@contextmanager
def use(cid: int, path: str = ""):
    """The channel's own browser, already on the right channel."""
    ch, name = db.one("SELECT * FROM channels WHERE id=?", cid), profile_of(cid)
    if not ch or not name:
        raise NeedLogin("Kênh không còn được kết nối")
    if not LOCK.acquire(blocking=False):
        raise QuotaWait("Chrome của YouTool đang được dùng", wait=600)
    try:
        with Browser(name) as b:
            b.be(ch["yt_id"], ch["title"])
            if b.enter(f"/channel/{ch['yt_id']}{path}") != ch["yt_id"]:
                raise WrongChannel(f"Studio mở kênh khác, không phải {ch['title']}, nên YouTool chưa đăng gì.")
            yield b
    except WrongChannel:
        db.update("channels", cid, status="need_login")
        raise
    except NeedLogin:
        signed_out(name)
        raise
    finally:
        LOCK.release()


# ---- đăng video -----------------------------------------------------------
def post(cid: int, path: str, title: str, description: str, tags: list[str], privacy: str, thumb: str | None = None, altered=False, progress=lambda vid: None, kids=False) -> tuple[str, list[str]]:
    """Fill in Studio's upload dialog. `progress('')` is called just before the file is handed over and `progress(id)` when
    the video id is known. From the first call on, any failure is Held: trying again could post twice."""
    if not Path(path).is_file():
        raise YTError("File video không còn trên máy")
    with use(cid, "/videos/upload?d=ud") as b:
        p, want = b.page, db.one("SELECT yt_id FROM channels WHERE id=?", cid)["yt_id"]
        box = p.locator(S["dialog"])
        try:
            p.locator(S["file"]).first.wait_for(state="attached", timeout=STEP * 1000)
        except Exception:
            b.guard()
            raise YTError("Không thấy ô chọn file trong YouTube Studio." + b.snap()) from None
        if (m := re.search(r"/channel/(UC[\w-]+)", p.url)) and m[1] != want:
            raise YTError("Studio vừa tự chuyển sang kênh khác, nên YouTool chưa đăng gì và sẽ thử lại")
        progress("")
        vid = ""

        def note():
            nonlocal vid
            if not vid:
                for a in box.locator(S["link"]).all():
                    if m := ID.search(a.get_attribute("href") or ""):
                        vid = m[1]
                        progress(vid)
                        break
            return vid

        def refused():
            b.guard()
            for e in box.locator(S["error"]).filter(visible=True).all():
                if t := e.inner_text().strip():
                    limit = re.search(r"limit|giới hạn", t, re.I)
                    raise (QuotaWait if limit else YTError)(f"YouTube Studio báo: {t[:200]}")

        def until(ok, seconds, what):
            end = time.time() + seconds
            while time.time() < end:
                refused()
                if ok():
                    return
                p.wait_for_timeout(500)
            raise YTError(f"YouTube Studio không phản hồi ở bước {what}")

        def see(sel):
            return box.locator(sel).filter(visible=True).first

        def choose(sel, what):
            r = see(sel)
            r.click(timeout=STEP * 1000)
            until(lambda: r.get_attribute("aria-checked") == "true", 10, what)

        def optional(what, fn):
            try:
                fn()
            except YTError:
                raise
            except Exception:
                missing.append(what)

        missing: list[str] = []
        try:
            p.locator(S["file"]).first.set_input_files(path)
            until(lambda: see(S["title"]).count(), 180, "nhận file")
            note()
            title = youtube._clean(title, 100)
            see(S["title"]).fill(title)
            about = youtube._desc(description)
            see(S["description"]).fill(about)
            lines = lambda t: [" ".join(x.split()) for x in t.splitlines() if x.strip()]
            until(lambda: lines(see(S["description"]).inner_text()) == lines(about), 10, "điền mô tả")
            until(lambda: see(S["title"]).inner_text().strip() == title, 10, "điền tiêu đề")
            if thumb:
                optional("ảnh bìa", lambda: box.locator(S["thumb"]).first.set_input_files(thumb, timeout=5000))
            choose(S["kids" if kids else "not_kids"], "dành cho trẻ em" if kids else "không dành cho trẻ em")

            def details():
                if not see(S["tags"]).count():
                    see(S["more"]).click(timeout=5000)
                    see(S["tags"]).wait_for(timeout=5000)
                if tags:
                    see(S["tags"]).fill(",".join(youtube._tags(tags)) + ",")
            optional("thẻ", details)
            if altered:  # khai báo bắt buộc: không khai được thì không đăng
                choose(S["altered"] % "YES", "khai báo nội dung AI")
            elif see(S["altered"] % "NO").count():
                choose(S["altered"] % "NO", "khai báo nội dung AI")
            for _ in range(6):
                note()
                if see(S["privacy"] % privacy.upper()).count():
                    break
                see(S["next"]).click(timeout=STEP * 1000)
                p.wait_for_timeout(1500)
            choose(S["privacy"] % privacy.upper(), "chọn chế độ hiển thị")
            until(note, 180, "tạo đường dẫn video")

            # Tải lên còn ghi %. Hết % và dòng chữ đứng yên một lúc nghĩa là đã tải và kiểm tra xong.
            last, since, end = None, time.time(), time.time() + 3 * 3600
            while True:
                refused()
                loc = box.locator(S["progress"]).filter(visible=True)
                now = loc.first.inner_text().strip() if loc.count() else ""
                if now != last:
                    last, since = now, time.time()
                if now and not re.search(r"\d\s?%", now) and time.time() - since >= SETTLE:
                    break
                if time.time() > end or (not now and time.time() - since > STEP):
                    raise YTError("Không biết video đã tải lên xong chưa")
                p.wait_for_timeout(1000)
            if f"/channel/{want}" not in p.url:
                raise YTError("Chrome không còn ở đúng kênh")
            see(S["done"]).click(timeout=STEP * 1000)
            warned = p.locator(S["warning"]).filter(visible=True)

            def closed():
                if warned.count():
                    raise YTError("YouTube cảnh báo trước khi đăng, cần bạn xem")
                return not see(S["next"]).count() and not see(S["done"]).count()
            until(closed, 120, "bấm đăng")
            return vid, missing
        except Exception as e:
            try:
                note()
            except Exception:
                pass
            if isinstance(e, NeedLogin):
                raise
            if isinstance(e, QuotaWait) and not vid:  # chưa có video nào được tạo, thử lại an toàn
                progress(None)
                raise
            why = str(e) if isinstance(e, YTError) else f"YouTube Studio khác với những gì YouTool biết ({type(e).__name__}: {str(e).splitlines()[0][:150]})"
            raise Held(f"{why}. {_draft(vid)}{b.snap()}") from e


def _draft(vid: str) -> str:
    where = f"{STUDIO}/video/{vid}/edit" if vid else f"{STUDIO} (mục Nội dung)"
    return f"Video có thể đang là bản nháp tại {where}. Hãy xem ở đó: đăng nốt rồi bấm 'Tôi đã đăng xong', hoặc xóa bản nháp rồi bấm 'Đăng lại'."


def upload(out: dict, script: dict, kids=False) -> dict:
    """Same result shape as youtube.upload. outputs.upload_url keeps 'studio:<id>' while the outcome is unknown."""
    if url := out["upload_url"]:
        if not url.startswith("studio:"):  # dở dang từ lúc kênh còn dùng API
            url = "studio:"
            db.update("outputs", out["id"], upload_url=url)
        raise Held("Lần đăng trước dừng giữa chừng. " + _draft(url[7:]))

    def progress(vid):
        db.update("outputs", out["id"], upload_url=None if vid is None else f"studio:{vid}")
    privacy = config.get("privacy")
    vid, missing = post(out["channel_id"], out["video_path"], out["title"], out["description"], db.loads(out["tags"], []), privacy,
                        out["thumb_path"], bool(script.get("realistic_ai")), progress, kids)
    if missing:
        db.log(f"Studio không cho điền: {', '.join(missing)}", "warn")
    return {"id": vid, "status": {"privacyStatus": privacy}}


def try_post(cid: int) -> None:
    """Post one short private clip, so the owner sees the whole path work before trusting it."""
    if status["state"] in ("open", "checking", "trying"):
        raise YTError("Chrome của YouTool đang bận")
    if not profile_of(cid):
        raise YTError("Kênh này không dùng profile Chrome")
    if not shutil.which("ffmpeg"):
        raise YTError("Máy chưa có ffmpeg nên chưa tạo được video thử")
    set_status("trying")

    def go():
        try:
            f = db.DATA / "video-thu.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:d=5", "-f", "lavfi", "-i", "sine=f=300:d=5",
                            "-pix_fmt", "yuv420p", "-shortest", str(f)], check=True, timeout=120)
            vid, missing = post(cid, str(f), "YouTool đăng thử", "Video thử ở chế độ riêng tư. Bạn có thể xóa.", ["youtool"], "private")
            set_status("ok", f"Đăng thử thành công ở chế độ riêng tư: https://youtu.be/{vid}" + (f". Không điền được: {', '.join(missing)}" if missing else ""))
            db.log(status["text"])
        except Exception as e:
            set_status("error", str(e)[:600])
            db.log(f"Đăng thử không được: {status['text']}", "error")
    threading.Thread(target=go, daemon=True).start()


# ---- số liệu --------------------------------------------------------------
def number(s: str) -> int | None:
    """'1,234' and '1.234' are whole numbers; anything shortened such as '1.2K' is not exact, so it is left out."""
    s = re.sub(r"[\s\u00a0\u202f]", "", s)
    return int(re.sub(r"\D", "", s)) if re.fullmatch(r"\d{1,3}([.,]\d{3})*|\d+", s) else None


def count(cell: str) -> int | None:
    """The first line that is a count: the likes cell also has '98.5%' and '12 likes'."""
    for line in cell.splitlines():
        if m := re.fullmatch(r"([\d.,\s]*\d)(\s+[^\d%]{2,})?", line.strip()):
            return number(m[1])
    return None


def decimal(s: str) -> float | None:
    """'1,234.5' and '1.234,5'. One or two digits after the last separator are decimals; three are a thousands group."""
    s = re.sub(r"[\s\u00a0\u202f]", "", s)
    if m := re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})*|\d+)[.,](\d{1,2})", s):
        return float(re.sub(r"\D", "", m[1]) + "." + m[2])
    return number(s)


def percent(s: str) -> float | None:
    """Only a value written as a percentage counts, so a bare number in another unit is never taken for one."""
    n = decimal(s.replace("%", "", 1)) if s.count("%") == 1 else None
    return n if n is not None and n <= 100 else None


def seconds(s: str) -> int | None:
    """'0:42' or '1:02:03'."""
    if not re.fullmatch(r"(\d+:)?\d{1,2}:\d{2}", s.strip()):
        return None
    n = 0
    for p in s.strip().split(":"):
        n = n * 60 + int(p)
    return n


def reach(b, cid: str) -> dict[str, dict]:
    """Impressions, click rate and watch time per video id, and for the whole channel under 'ALL'. Anything unreadable stays None."""
    b.page.goto(f"{STUDIO}/channel/{cid}" + EXPLORE.format(cid=cid), wait_until="domcontentloaded", timeout=60_000)
    rows, got, end = b.page.locator(S["explore_row"]), [], time.time() + STEP / 2
    while time.time() < end:
        b.guard()
        now = rows.evaluate_all(ROWS)
        if now and now == got:  # bảng đã đứng yên
            break
        got = now
        b.page.wait_for_timeout(1000)
    if f"/channel/{cid}" not in b.page.url:
        raise YTError("Chrome không còn ở đúng kênh")
    return {k: {"impressions": number(m.get("VIDEO_THUMBNAIL_IMPRESSIONS", "")), "ctr": percent(m.get("VIDEO_THUMBNAIL_IMPRESSIONS_VTR", "")),
                "watch_hours": decimal(m.get("EXTERNAL_WATCH_TIME", "")), "avg_view": seconds(m.get("AVERAGE_WATCH_TIME", ""))} for k, m in got}


def stats(cid: int) -> tuple[dict, dict[str, dict]]:
    """Subscribers from the dashboard, and views, likes and comments from the content list, as the owner sees them."""
    with use(cid) as b:
        p = b.page
        try:
            p.locator(S["subscribers"]).first.wait_for(timeout=20_000)
        except Exception:
            pass
        subs, vids, listed = number(b.text(S["subscribers"])), {}, False
        root = p.url.split("?")[0].split("/channel/")[0] + re.search(r"/channel/UC[\w-]+", p.url)[0]
        for tab in ("upload", "short"):
            p.goto(f"{root}/videos/{tab}", wait_until="domcontentloaded", timeout=60_000)
            try:
                p.locator(S["row"]).first.wait_for(timeout=15_000)
            except Exception:
                b.guard()
                continue  # tab trống
            listed = True
            for _ in range(20):
                first = p.locator(S["row"]).first.inner_text()
                for r in p.locator(S["row"]).all():
                    hrefs = r.locator("a[href]").evaluate_all("a=>a.map(x=>x.getAttribute('href')).join(' ')")
                    if m := ID.search(hrefs):
                        cell = lambda n: count(next(iter(r.locator(f".tablecell-{n}").all_inner_texts()), ""))
                        vids[m[1]] = {"views": cell("views"), "likes": cell("likes"), "comments": cell("comments")}
                nxt = p.locator(S["next_page"]).filter(visible=True).first
                if not nxt.count() or nxt.get_attribute("aria-disabled") == "true" or nxt.is_disabled():
                    break
                nxt.click()
                for _ in range(20):
                    p.wait_for_timeout(500)
                    if p.locator(S["row"]).count() and p.locator(S["row"]).first.inner_text() != first:
                        break
                else:
                    break
        seen = [v["views"] for v in vids.values() if v["views"] is not None]
        if subs is None and not seen:
            raise YTError("Không đọc được số liệu trong YouTube Studio." + b.snap())
        try:
            more = reach(b, re.search(r"UC[\w-]+", root)[0])
        except NeedLogin:
            raise
        except Exception as e:  # phần này hỏng thì vẫn giữ số liệu đã đọc được
            more = {}
            db.log(f"Không mở được YouTube Analytics: {type(e).__name__}", "warn")
        if vids and not any(v is not None for m in more.values() for v in m.values()):
            db.log("Chưa đọc được CTR và thời gian xem trong YouTube Analytics. Kênh mới thường chưa có số liệu này.", "warn")
        for k, v in vids.items():
            v.update(more.get(k, {}))
        return {"views": sum(seen) if seen else (None if listed else 0), "subscribers": subs, **more.get("ALL", {})}, vids


def forget(name: str) -> None:
    if not LOCK.acquire(blocking=False):
        raise YTError("Chrome của YouTool đang bận. Hãy thử lại sau ít phút.")
    try:
        shutil.rmtree(profile_dir(name), ignore_errors=True)
        config.put("chrome_found", [f for f in found() if f["profile"] != name])
    finally:
        LOCK.release()
