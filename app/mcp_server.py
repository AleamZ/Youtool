"""MCP: lets an outside AI (Claude Code, Cursor, ...) run the channel with the same powers as the built-in brain."""
import json

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from . import config, db, engine, gen, local, phases, project as projects
from .schemas import Plan, Script, Strategy, Translation

mcp = MCPServer("youtool", instructions="""Điều khiển một kênh YouTube tự vận hành. Bắt đầu bằng get_status.
Khi bộ não là 'mcp', bạn là người viết: tạo chiến lược (set_strategy), thêm video (add_video), rồi với mỗi video ở trạng thái
needs_script gọi submit_script, và needs_translation gọi submit_translation cho từng ngôn ngữ còn thiếu. Công cụ sẽ tự đọc lời, dựng hình,
kiểm tra kỹ thuật và đăng theo lịch. Không bịa số liệu; ghi URL nguồn. Kiểu hình khả dụng nằm trong get_status.
Mỗi kênh có mục tiêu, chiến dịch và lịch riêng. get_status liệt kê các kênh trong cac_kenh; truyền channel (id) để chọn kênh, 0 là kênh đầu tiên.
Dự án là một sản phẩm được quảng bá, có tư liệu, mục tiêu, chiến dịch riêng, nằm trong cac_du_an; truyền project (id) để làm việc với dự án, 0 là nội dung chung của kênh.
Mỗi dự án có kế hoạch chia thành phase (ke_hoach trong get_status). Dự án chưa có phase nào đang mở thì gọi set_project_plan. Bước loại ai đang running là việc của bạn: làm xong gọi finish_project_step kèm kết quả.
Kiểu hình asset chiếu ảnh hoặc clip thật của dự án: video_prompt là số tư liệu, ví dụ '12' hoặc '12@35' (từ giây 35), hoặc 'm57' để quay mô hình 3D số 57 của sản phẩm.
Dự án có thu_muc_tren_may thì dùng find_files và read_file để tra tài liệu, dữ liệu và mô hình trong đó.
Khóa API, đăng nhập và cài đặt chi tiêu chỉ đổi được trên trang quản lý.""")

# Bên ngoài không được tự nới quyền hay hạn mức chi tiêu của chính nó.
ALLOWED = {"videos_per_week", "publish_hour", "report_hour", "languages", "niche", "forbidden", "ai_clips_per_video"}


@mcp.tool()
def get_status(channel: int = 0, project: int = 0) -> dict:
    """Tình trạng kênh: mục tiêu, chiến dịch, việc cần làm, video đang chờ, số liệu và hạn mức hôm nay."""
    ch = engine.must_desk(channel, project)
    return {"tam_dung": config.get("paused"), "bo_nao": config.get("ai_provider"), "channel": engine.key(ch),
            "cac_kenh": db.q("SELECT id,title,language,status,follows dang_ban_dich_cua FROM channels ORDER BY id"), "chien_dich": engine.campaign(ch), **engine.facts(ch), **engine.context(ch),
            **({"ke_hoach": phases.outline(project)} if project else {}),
            "cac_du_an": db.q("SELECT id,name ten,brief mo_ta,status,channel_id FROM projects WHERE status!='closed' ORDER BY id"),
            "video_dang_lam": [{**v, "thieu_ban_dich": missing(v["id"]) if v["status"] == "needs_translation" else []} for v in
                               db.q(f"SELECT id,title,angle,format,status,error,project_id FROM videos WHERE status NOT IN('published','cancelled') AND demo=0 AND {engine.mine(ch if project else engine.everything(ch))} ORDER BY publish_at LIMIT 30")],
            "kieu_hinh": ["title", "points", "stat", "bars", "quote"] + ["blender"] * config.get("use_blender") + ["ai_video"] * config.get("use_ai_video") + ["ai_image"] * config.get("use_ai_image") + ["model3d"] * bool(gen.provider()) + ["asset"] * bool(project and (engine.assets(project) or engine.can_show_models() and local.models_for(project, "", 1)))}


@mcp.tool()
def find_files(project: int, query: str, kind: str = "") -> list[dict]:
    """Tìm trong các thư mục chủ kênh đã cho dự án đọc: theo tên, mô tả và nội dung. kind: doc, code, image, clip, model hoặc rỗng."""
    return local.search(project, query, kind)


@mcp.tool()
def read_file(project: int, file_id: int, start: int = 0) -> dict:
    """Đọc một file chữ tìm được bằng find_files, mỗi lần 14000 ký tự từ vị trí start."""
    return local.read(project, file_id, start)


def missing(vid) -> list[str]:
    v = db.one("SELECT script,channel_id FROM videos WHERE id=?", vid)
    d, ch = db.loads(v["script"], {"tr": {}}), engine.channel(v["channel_id"])
    return [x for x in engine.cfg(ch, "languages") if x != engine.main_lang(ch) and x not in d["tr"]]


@mcp.tool()
def add_goal(text: str, metric: str = "", target: float | None = None, deadline: str = "", channel: int = 0, project: int = 0) -> int:
    """Thêm mục tiêu. metric: 'subscribers', 'views', 'videos' hoặc để trống. deadline dạng YYYY-MM-DD."""
    if metric not in ("", "subscribers", "views", "videos") or not text.strip():
        raise ValueError("metric không hợp lệ hoặc thiếu nội dung")
    d = engine.must_desk(channel, project)
    return db.insert("goals", channel_id=engine.key(d), project_id=engine.pkey(d), text=text[:500], metric=metric, target=target, deadline=deadline[:10])


@mcp.tool()
def add_project(name: str, brief: str, audience: str = "", links: str = "", goal: str = "", channel: int = 0) -> int:
    """Tạo dự án cho một sản phẩm. brief: sản phẩm là gì, có gì hay. links: mỗi dòng một đường dẫn. Ảnh và clip do chủ kênh tải lên ở trang Dự án."""
    return projects.create(name, brief, audience, links, channel, goal)


@mcp.tool()
def set_project_plan(project: int, plan: Plan) -> int:
    """Đặt kế hoạch theo phase cho dự án. Thay các phase chưa xong; video chưa viết kịch bản của chúng bị hủy."""
    if not project:
        raise ValueError("Thiếu số dự án")
    n = phases.replace(engine.must_desk(0, project).project["id"], plan)
    engine.kick()
    return n


@mcp.tool()
def finish_project_step(project: int, step: int, result: str) -> str:
    """Nộp kết quả một bước loại ai. Kết quả được lưu vào kiến thức của dự án."""
    if phases.step(project, step)["kind"] != "ai" or not result.strip():
        raise ValueError("Chỉ nộp được kết quả cho bước loại ai, và cần có nội dung")
    phases.finish_step(project, step, result)
    engine.kick()
    return "Đã xong bước"


@mcp.tool()
def set_strategy(strategy: Strategy, channel: int = 0, project: int = 0) -> int:
    """Đặt chiến lược và mở chiến dịch mới. Chiến dịch cũ được lưu trữ, video chưa viết kịch bản bị hủy."""
    return engine.set_strategy(strategy, False, engine.must_desk(channel, project))


@mcp.tool()
def add_video(title: str, angle: str, format: str = "long", channel: int = 0, project: int = 0) -> int:
    """Thêm một ý tưởng video vào lịch. format: 'long' (16:9) hoặc 'short' (9:16)."""
    if format not in ("long", "short") or not title.strip():
        raise ValueError("format phải là long hoặc short, và cần có tiêu đề")
    vid = engine.add_video(title, angle, format, False, engine.must_desk(channel, project))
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
    """Nộp kịch bản cho video đang ở trạng thái planned, needs_script hoặc held. YouTool vẽ truyện tranh cho chủ kênh xem trước, chủ kênh đồng ý thì mới dựng."""
    v = db.one("SELECT status,script,project_id FROM videos WHERE id=?", video_id)
    if not v or v["status"] not in ("planned", "needs_script", "held"):
        raise ValueError("Video không ở trạng thái nhận kịch bản")
    engine.replace_script(video_id, engine.normalize(script.model_dump(), v["project_id"]), None, v["script"])
    engine.kick()
    return "Đã nhận kịch bản. " + ("YouTool vẽ truyện tranh, chủ kênh xem xong mới dựng video" if config.get("comic_first") else "Bắt đầu dựng")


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
def update_setting(key: str, value: str, channel: int = 0, project: int = 0) -> str:
    """Đổi cài đặt vận hành. value là JSON. Chỉ nhận: videos_per_week, publish_hour, report_hour, languages, niche, forbidden, ai_clips_per_video."""
    if key not in ALLOWED:
        raise ValueError("Cài đặt này chỉ đổi được trên trang quản lý")
    try:
        v = json.loads(value)
    except ValueError:
        v = value
    v = config.validate(key, v)
    if key in config.CHANNEL_KEYS:
        engine.put_cfg(engine.must_desk(channel, project), key, v)
    else:
        config.put(key, v)
    return "Đã lưu"


@mcp.tool()
def pause() -> str:
    """Tạm dừng mọi hoạt động. Chỉ chủ kênh mới bật lại được trên trang quản lý."""
    config.put("paused", True)
    db.log("AI bên ngoài đã tạm dừng hệ thống", "warn")
    return "Đã tạm dừng"


@mcp.tool()
def write_report(body: str, channel: int = 0) -> str:
    """Ghi báo cáo hôm nay (Markdown) và gửi cho chủ kênh."""
    engine.save_report(body[:8000], None, engine.must_channel(channel))
    return "Đã lưu báo cáo"


def asgi():
    # Cổng này đã được bảo vệ bằng mã truy cập, nên không cần khóa theo tên máy chủ.
    return mcp.streamable_http_app(stateless_http=True, json_response=True, transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
