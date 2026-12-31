"""MCP: lets an outside AI (Claude Code, Cursor, ...) run the channel with the same powers as the built-in brain."""
import json

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from . import config, db, engine
from .schemas import Script, Strategy, Translation

mcp = MCPServer("youtool", instructions="""Điều khiển một kênh YouTube tự vận hành. Bắt đầu bằng get_status.
Khi bộ não là 'mcp', bạn là người viết: tạo chiến lược (set_strategy), thêm video (add_video), rồi với mỗi video ở trạng thái
needs_script gọi submit_script, và needs_translation gọi submit_translation cho từng ngôn ngữ còn thiếu. Công cụ sẽ tự đọc lời, dựng hình,
kiểm tra kỹ thuật và đăng theo lịch. Không bịa số liệu; ghi URL nguồn. Kiểu hình khả dụng nằm trong get_status.
Khóa API, đăng nhập và cài đặt chi tiêu chỉ đổi được trên trang quản lý.""")

# Bên ngoài không được tự nới quyền hay hạn mức chi tiêu của chính nó.
ALLOWED = {"videos_per_week", "publish_hour", "report_hour", "languages", "niche", "forbidden", "ai_clips_per_video"}


@mcp.tool()
def get_status() -> dict:
    """Tình trạng kênh: mục tiêu, chiến dịch, việc cần làm, video đang chờ, số liệu và hạn mức hôm nay."""
    return {"tam_dung": config.get("paused"), "bo_nao": config.get("ai_provider"), "chien_dich": engine.campaign(), **engine.context(), **engine.facts(),
            "video_dang_lam": [{**v, "thieu_ban_dich": missing(v["id"]) if v["status"] == "needs_translation" else []} for v in
                               db.q("SELECT id,title,angle,format,status,error FROM videos WHERE status NOT IN('published','cancelled') AND demo=0 ORDER BY publish_at LIMIT 30")],
            "kieu_hinh": ["title", "points", "stat", "bars", "quote"] + ["blender"] * config.get("use_blender") + ["ai_video"] * config.get("use_ai_video")}


def missing(vid) -> list[str]:
    d = db.loads(db.one("SELECT script FROM videos WHERE id=?", vid)["script"], {"tr": {}})
    return [x for x in config.get("languages") if x != engine.main_lang() and x not in d["tr"]]


@mcp.tool()
def add_goal(text: str, metric: str = "", target: float | None = None, deadline: str = "") -> int:
    """Thêm mục tiêu. metric: 'subscribers', 'views', 'videos' hoặc để trống. deadline dạng YYYY-MM-DD."""
    if metric not in ("", "subscribers", "views", "videos") or not text.strip():
        raise ValueError("metric không hợp lệ hoặc thiếu nội dung")
    return db.insert("goals", text=text[:500], metric=metric, target=target, deadline=deadline[:10])


@mcp.tool()
def set_strategy(strategy: Strategy) -> int:
    """Đặt chiến lược và mở chiến dịch mới. Chiến dịch cũ được lưu trữ, video chưa viết kịch bản bị hủy."""
    return engine.set_strategy(strategy)


@mcp.tool()
def add_video(title: str, angle: str, format: str = "long") -> int:
    """Thêm một ý tưởng video vào lịch. format: 'long' (16:9) hoặc 'short' (9:16)."""
    if format not in ("long", "short") or not title.strip():
        raise ValueError("format phải là long hoặc short, và cần có tiêu đề")
    vid = engine.add_video(title, angle, format)
    engine.kick()
    return vid


@mcp.tool()
def get_video(video_id: int) -> dict:
    """Chi tiết một video: kịch bản, bản dịch, kết quả kiểm duyệt và các bản đã xuất."""
    v = db.one("SELECT * FROM videos WHERE id=?", video_id)
    if not v:
        raise ValueError("Không có video này")
    v["script"], v["qa"] = db.loads(v["script"]), db.loads(v["qa"])
    v["outputs"] = db.q("SELECT language,kind,status,title,youtube_id,privacy,duration FROM outputs WHERE video_id=?", video_id)
    return v


@mcp.tool()
def submit_script(video_id: int, script: Script) -> str:
    """Nộp kịch bản cho video đang ở trạng thái planned, needs_script hoặc held. Việc dựng hình bắt đầu ngay."""
    v = db.one("SELECT status FROM videos WHERE id=?", video_id)
    if not v or v["status"] not in ("planned", "needs_script", "held"):
        raise ValueError("Video không ở trạng thái nhận kịch bản")
    if db.one("SELECT 1 FROM outputs WHERE video_id=? AND (upload_url IS NOT NULL OR youtube_id IS NOT NULL)", video_id):
        raise ValueError("Video đã bắt đầu tải lên YouTube")
    import shutil
    shutil.rmtree(db.DATA / "videos" / str(video_id), ignore_errors=True)
    db.run("DELETE FROM outputs WHERE video_id=?", video_id)
    engine.save_script(video_id, engine.normalize(script.model_dump()), None)
    engine.kick()
    return "Đã nhận kịch bản, bắt đầu dựng"


@mcp.tool()
def submit_translation(video_id: int, language: str, translation: Translation) -> str:
    """Nộp bản địa hóa cho một ngôn ngữ. Phải đủ số cảnh như bản gốc."""
    v = db.one("SELECT status,script FROM videos WHERE id=?", video_id)
    if not v or v["status"] != "needs_translation" or language not in missing(video_id):
        raise ValueError("Video không cần bản dịch này")
    engine.store_translation(video_id, language, engine.apply_translation(db.loads(v["script"])["main"], translation))
    left = missing(video_id)
    if not left:
        db.enqueue("render", video_id)
    return f"Còn thiếu: {', '.join(left)}" if left else "Đủ bản dịch, bắt đầu dựng"


@mcp.tool()
def cancel_video(video_id: int) -> str:
    """Hủy một video chưa đăng."""
    engine.cancel_video(video_id)
    return "Đã hủy"


@mcp.tool()
def update_setting(key: str, value: str) -> str:
    """Đổi cài đặt vận hành. value là JSON. Chỉ nhận: videos_per_week, publish_hour, report_hour, languages, niche, forbidden, ai_clips_per_video."""
    if key not in ALLOWED:
        raise ValueError("Cài đặt này chỉ đổi được trên trang quản lý")
    try:
        v = json.loads(value)
    except ValueError:
        v = value
    config.put(key, config.validate(key, v))
    return "Đã lưu"


@mcp.tool()
def pause() -> str:
    """Tạm dừng mọi hoạt động. Chỉ chủ kênh mới bật lại được trên trang quản lý."""
    config.put("paused", True)
    db.log("AI bên ngoài đã tạm dừng hệ thống", "warn")
    return "Đã tạm dừng"


@mcp.tool()
def write_report(body: str) -> str:
    """Ghi báo cáo hôm nay (Markdown) và gửi cho chủ kênh."""
    engine.save_report(body[:8000])
    return "Đã lưu báo cáo"


def asgi():
    # Cổng này đã được bảo vệ bằng mã truy cập, nên không cần khóa theo tên máy chủ.
    return mcp.streamable_http_app(stateless_http=True, json_response=True, transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
