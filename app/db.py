"""SQLite storage. One file, WAL mode, one connection per thread."""
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

DATA = Path(os.environ.get("YOUTOOL_DATA", "./data")).resolve()
_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS channels(
  id INTEGER PRIMARY KEY, yt_id TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
  language TEXT NOT NULL DEFAULT '', is_main INTEGER NOT NULL DEFAULT 0,
  token TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ok', created REAL NOT NULL,
  follows INTEGER,                          -- NULL: chiến dịch riêng; có số: đăng bản dịch của kênh đó
  settings TEXT NOT NULL DEFAULT '{}', handle TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS goals(
  id INTEGER PRIMARY KEY, text TEXT NOT NULL, metric TEXT NOT NULL DEFAULT '',
  target REAL, deadline TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active',
  created REAL NOT NULL, channel_id INTEGER, project_id INTEGER);
CREATE TABLE IF NOT EXISTS campaigns(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, strategy TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active', created REAL NOT NULL, channel_id INTEGER, project_id INTEGER);
CREATE TABLE IF NOT EXISTS videos(
  id INTEGER PRIMARY KEY, campaign_id INTEGER, title TEXT NOT NULL, angle TEXT NOT NULL DEFAULT '',
  format TEXT NOT NULL DEFAULT 'long', status TEXT NOT NULL DEFAULT 'planned',
  script TEXT, qa TEXT, error TEXT NOT NULL DEFAULT '', publish_at REAL, demo INTEGER NOT NULL DEFAULT 0,
  approved INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, channel_id INTEGER, project_id INTEGER,  -- approved: 1 chủ kênh duyệt, 2 Lead duyệt
  tries INTEGER NOT NULL DEFAULT 0, rush REAL NOT NULL DEFAULT 0,
  comic TEXT NOT NULL DEFAULT '', replot TEXT NOT NULL DEFAULT '');         -- truyện tranh xem trước: rỗng là chưa vẽ xong, lead là chờ Lead xem, wait là chờ chủ kênh xem, ok là được dựng. tries: số lần YouTool đã tự làm lại sau khi hỏng
CREATE TABLE IF NOT EXISTS projects(       -- mỗi sản phẩm một dự án; project_id NULL ở bảng khác: nội dung chung của kênh
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, brief TEXT NOT NULL DEFAULT '', audience TEXT NOT NULL DEFAULT '', links TEXT NOT NULL DEFAULT '',
  channel_id INTEGER, settings TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'active', created REAL NOT NULL);  -- active | paused | closed
CREATE TABLE IF NOT EXISTS assets(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, kind TEXT NOT NULL, file TEXT NOT NULL, name TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
  width INTEGER, height INTEGER, duration REAL, created REAL NOT NULL);  -- kind: logo | image | clip
CREATE TABLE IF NOT EXISTS notes(          -- kiến thức của dự án; source: user | file | ai
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'user', created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS folders(        -- thư mục trên máy mà dự án được đọc; chỉ đọc
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, path TEXT NOT NULL, settings TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', scanned REAL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS files(          -- kind: doc | code | image | clip | model; state: new | look | seen | done | skip | error
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, folder_id INTEGER NOT NULL, rel TEXT NOT NULL, kind TEXT NOT NULL, size INTEGER NOT NULL, mtime REAL NOT NULL, state TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '', what TEXT NOT NULL DEFAULT '', use INTEGER NOT NULL DEFAULT 0, rank INTEGER NOT NULL DEFAULT 0, edited INTEGER NOT NULL DEFAULT 0,
  asset_id INTEGER, note_id INTEGER, turn INTEGER NOT NULL DEFAULT 0, role TEXT NOT NULL DEFAULT '', rig TEXT NOT NULL DEFAULT '', film TEXT NOT NULL DEFAULT '', created REAL NOT NULL, UNIQUE(folder_id, rel));
CREATE INDEX IF NOT EXISTS files_of ON files(project_id, kind, state);
CREATE TABLE IF NOT EXISTS phases(         -- status: todo | running | done | dropped
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, name TEXT NOT NULL, goal TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'todo', created REAL NOT NULL, started REAL, finished REAL);
CREATE TABLE IF NOT EXISTS steps(          -- kind: video | ai (user: kế hoạch cũ, đã xong); status: todo | running | done | failed | dropped
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, phase_id INTEGER NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
  format TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'todo', video_id INTEGER, result TEXT NOT NULL DEFAULT '', created REAL NOT NULL,
  tries INTEGER NOT NULL DEFAULT 0, rush REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS outputs(
  id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL, language TEXT NOT NULL,
  kind TEXT NOT NULL,                       -- main | channel | dub
  channel_id INTEGER, status TEXT NOT NULL DEFAULT 'pending',
  title TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '[]',
  video_path TEXT, audio_path TEXT, srt_path TEXT, thumb_path TEXT, duration REAL,
  upload_url TEXT, youtube_id TEXT, privacy TEXT, extras_done INTEGER NOT NULL DEFAULT 0,
  published REAL, UNIQUE(video_id, language));
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, ref INTEGER, status TEXT NOT NULL DEFAULT 'queued',
  run_at REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
  created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS jobs_due ON jobs(status, run_at);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL NOT NULL, level TEXT NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat(id INTEGER PRIMARY KEY, ts REAL NOT NULL, channel_id INTEGER NOT NULL DEFAULT 0, role TEXT NOT NULL,
  text TEXT NOT NULL, actions TEXT NOT NULL DEFAULT '[]', state TEXT NOT NULL DEFAULT '', project_id INTEGER, extra TEXT NOT NULL DEFAULT '{}');  -- state: '' | working | error
CREATE TABLE IF NOT EXISTS chat_files(id INTEGER PRIMARY KEY, chat_id INTEGER, name TEXT NOT NULL, kind TEXT NOT NULL, file TEXT NOT NULL, created REAL NOT NULL);  -- kind: image | clip | doc
CREATE TABLE IF NOT EXISTS skills(         -- skill của từng vai trong đội; tasks: việc dùng tới, [] là mọi việc
  id INTEGER PRIMARY KEY, role TEXT NOT NULL, name TEXT NOT NULL, about TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, tasks TEXT NOT NULL DEFAULT '[]', on_ INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS approvals(      -- status: wait (chờ CEO) | ok | no | up (Lead muốn CEO xem bản cuối); by_: lead | ceo; ref: video
  id INTEGER PRIMARY KEY, matter TEXT NOT NULL, ref INTEGER, channel_id INTEGER, project_id INTEGER, title TEXT NOT NULL, payload TEXT, status TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '', by_ TEXT NOT NULL, created REAL NOT NULL, decided REAL);
CREATE INDEX IF NOT EXISTS approvals_of ON approvals(matter, ref, status);
CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, ts REAL NOT NULL, day TEXT NOT NULL,
  provider TEXT NOT NULL, units REAL NOT NULL, usd REAL NOT NULL, note TEXT NOT NULL DEFAULT '', account INTEGER);
CREATE TABLE IF NOT EXISTS accounts(       -- state: ok | empty (out of credit until `until`) | bad; tier: 'may' = the computer's own sign-in, 'free' or the plan's name
  id INTEGER PRIMARY KEY, service TEXT NOT NULL, name TEXT NOT NULL, secret TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'ok',
  until REAL, error TEXT NOT NULL DEFAULT '', tier TEXT NOT NULL DEFAULT '', left_ TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS stats(day TEXT NOT NULL, scope TEXT NOT NULL, ref TEXT NOT NULL,
  views INTEGER, likes INTEGER, comments INTEGER, subscribers INTEGER,
  impressions INTEGER, ctr REAL,            -- lượt hiện ảnh bìa và % người bấm
  watch_hours REAL, avg_view REAL,          -- tổng giờ xem và số giây xem trung bình
  source TEXT NOT NULL DEFAULT 'api',       -- api | studio
  PRIMARY KEY(day, scope, ref));
CREATE TABLE IF NOT EXISTS reports(day TEXT NOT NULL, body TEXT NOT NULL, facts TEXT NOT NULL, created REAL NOT NULL,
  channel_id INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, channel_id));
"""


_migrating = threading.Lock()


def _migrate(c: sqlite3.Connection) -> None:
    """Bring a database from before channels had campaigns of their own up to date."""
    cols = lambda t: {r[1] for r in c.execute(f"PRAGMA table_info({t})")}
    if "follows" in cols("channels") and "channel_id" in cols("reports") and "source" in cols("stats") and "project_id" in cols("videos") and "project_id" in cols("chat") and "extra" in cols("chat") and "handle" in cols("channels") and "rig" in cols("files") and "account" in cols("usage") and "tries" in cols("steps") and "rush" in cols("steps") and "replot" in cols("videos") and "film" in cols("files"):
        return
    c.execute("BEGIN IMMEDIATE")
    try:
        for t in ("goals", "campaigns", "videos"):
            if "channel_id" not in cols(t):
                c.execute(f"ALTER TABLE {t} ADD COLUMN channel_id INTEGER")
            if "project_id" not in cols(t):
                c.execute(f"ALTER TABLE {t} ADD COLUMN project_id INTEGER")
        if "project_id" not in cols("chat"):
            c.execute("ALTER TABLE chat ADD COLUMN project_id INTEGER")
        if "extra" not in cols("chat"):
            c.execute("ALTER TABLE chat ADD COLUMN extra TEXT NOT NULL DEFAULT '{}'")
        for t in ("videos", "steps"):
            if "tries" not in cols(t):
                c.execute(f"ALTER TABLE {t} ADD COLUMN tries INTEGER NOT NULL DEFAULT 0")
            if "rush" not in cols(t):
                c.execute(f"ALTER TABLE {t} ADD COLUMN rush REAL NOT NULL DEFAULT 0")  # lúc chủ kênh bảo làm ngay, 0 là không
        if "replot" not in cols("videos"):
            c.execute("ALTER TABLE videos ADD COLUMN replot TEXT NOT NULL DEFAULT ''")
        if "comic" not in cols("videos"):
            c.execute("ALTER TABLE videos ADD COLUMN comic TEXT NOT NULL DEFAULT ''")
            c.execute("UPDATE videos SET comic='ok' WHERE id IN(SELECT video_id FROM outputs)")  # phim đã dựng thì thôi
        if "account" not in cols("usage"):
            c.execute("ALTER TABLE usage ADD COLUMN account INTEGER")
        if "rig" not in cols("files"):
            for k in ("turn INTEGER NOT NULL DEFAULT 0", "role TEXT NOT NULL DEFAULT ''", "rig TEXT NOT NULL DEFAULT ''"):
                c.execute(f"ALTER TABLE files ADD COLUMN {k}")
            c.execute("UPDATE files SET state='look' WHERE kind='model' AND state IN('seen','done')")  # hình cũ chỉ có một phía và có thể bị đen
        if "film" not in cols("files"):
            c.execute("ALTER TABLE files ADD COLUMN film TEXT NOT NULL DEFAULT ''")
        if "handle" not in cols("channels"):
            c.execute("ALTER TABLE channels ADD COLUMN handle TEXT NOT NULL DEFAULT ''")
        if "follows" not in cols("channels"):
            c.execute("ALTER TABLE channels ADD COLUMN settings TEXT NOT NULL DEFAULT '{}'")
            c.execute("ALTER TABLE channels ADD COLUMN follows INTEGER")
            c.execute("UPDATE channels SET follows=(SELECT id FROM channels WHERE is_main=1) WHERE is_main=0")  # trước đây kênh phụ đăng bản dịch
        if "channel_id" not in cols("reports"):
            c.execute("ALTER TABLE reports RENAME TO reports_old")
            c.execute("CREATE TABLE reports(day TEXT NOT NULL, body TEXT NOT NULL, facts TEXT NOT NULL, created REAL NOT NULL, channel_id INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, channel_id))")
            c.execute("INSERT INTO reports SELECT day,body,facts,created,0 FROM reports_old")
            c.execute("DROP TABLE reports_old")
        if "source" not in cols("stats"):
            for k in ("impressions INTEGER", "ctr REAL", "watch_hours REAL", "avg_view REAL", "source TEXT NOT NULL DEFAULT 'api'"):
                c.execute(f"ALTER TABLE stats ADD COLUMN {k}")
            c.execute("""UPDATE stats SET source='studio' WHERE ref IN(SELECT yt_id FROM channels WHERE token LIKE 'chrome:%')
                OR ref IN(SELECT youtube_id FROM outputs WHERE channel_id IN(SELECT id FROM channels WHERE token LIKE 'chrome:%'))""")
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise


def conn() -> sqlite3.Connection:
    c = getattr(_local, "c", None)
    if c is None or _local.path != str(DATA):
        DATA.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(DATA / "youtool.db", timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        with _migrating:
            c.executescript(SCHEMA)
            _migrate(c)
        _local.c, _local.path = c, str(DATA)
    return c


def q(sql, *a) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, a).fetchall()]


def one(sql, *a) -> dict | None:
    r = conn().execute(sql, a).fetchone()
    return dict(r) if r else None


def run(sql, *a) -> int:
    """Execute a write; returns the new row id for INSERT, else the affected row count."""
    cur = conn().execute(sql, a)
    return cur.lastrowid if sql.lstrip()[:6].upper() == "INSERT" else cur.rowcount


def insert(table: str, **kw) -> int:
    kw.setdefault("created", time.time())
    return run(f"INSERT INTO {table}({','.join(kw)}) VALUES({','.join('?' * len(kw))})", *kw.values())


def update(table: str, id_: int, **kw) -> int:
    return run(f"UPDATE {table} SET {','.join(k + '=?' for k in kw)} WHERE id=?", *kw.values(), id_)


def log(text: str, level: str = "info") -> None:
    run("INSERT INTO events(ts,level,text) VALUES(?,?,?)", time.time(), level, text[:2000])
    print(f"[{level}] {text[:500]}", flush=True)


def enqueue(kind: str, ref: int | None = None, run_at: float | None = None) -> int | None:
    """Queue a job unless the same one is already waiting or running."""
    if one("SELECT 1 FROM jobs WHERE kind=? AND ref IS ? AND status IN('queued','running')", kind, ref):
        return None
    now = time.time()
    return run("INSERT INTO jobs(kind,ref,run_at,created,updated) VALUES(?,?,?,?,?)", kind, ref, run_at or now, now, now)


def hurry(kind: str, ref: int) -> None:
    """Queue a job ahead of everything else, or move it there when it already waits."""
    if not run("UPDATE jobs SET run_at=1, error='' WHERE kind=? AND ref=? AND status='queued'", kind, ref):
        enqueue(kind, ref, 1)


def loads(s, default=None):
    try:
        return json.loads(s) if s else default
    except ValueError:
        return default
