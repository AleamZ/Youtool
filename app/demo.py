"""Offline sample brain, so the whole pipeline can be tried with no keys. Demo videos are never uploaded."""
from .schemas import Cuts, Ideas, Knowledge, Package, Plan, ReportText, Review, Script, SkillDraft, Strategy, Translation, Verdict


def _scene(narration, visual, heading, **kw):
    base = dict(points=[], stat="", bars=[], objects=[], video_prompt="")
    return dict(narration=narration, visual=visual, heading=heading, **{**base, **kw})


def answer(schema, prompt):
    if schema is Strategy:
        d = dict(name="Chiến dịch mẫu", audience="Người thử công cụ", positioning="Dữ liệu mẫu, chưa phải chiến lược thật",
                 pillars=["Khoa học vui", "Con số thú vị", "Giải thích bằng 3D"], format_mix="1 video dài, 2 Shorts mỗi tuần",
                 phases=["Tuần 1-4: thử định dạng", "Tuần 5-12: nhân đôi định dạng tốt nhất"], language_notes="Bản mẫu",
                 risks="Bản mẫu", channel_description="Kênh mẫu", channel_keywords=["mẫu"])
    elif schema is Ideas:
        d = dict(ideas=[dict(title="Vì sao bầu trời màu xanh?", angle="Giải thích bằng mô hình 3D", format="short"),
                        dict(title="Mặt Trăng đang rời xa Trái Đất", angle="Một con số gây bất ngờ", format="long"),
                        dict(title="Ánh sáng đi nhanh cỡ nào?", angle="So sánh trực quan", format="short")])
    elif schema is Script:
        d = dict(title="Vì sao bầu trời màu xanh?", description="Video mẫu do chế độ thử tạo ra.", tags=["khoa học"],
                 thumbnail_text="Trời xanh vì sao?", sources=[], realistic_ai=False, scenes=[
            _scene("Bầu trời không hề có màu xanh như bạn nghĩ.", "title", "Vì sao bầu trời màu xanh?"),
            _scene("Ánh sáng mặt trời là hỗn hợp của nhiều màu.", "blender", "Ánh sáng gồm nhiều màu", objects=[
                dict(shape="sphere", color="yellow", x=0, y=0, z=1, size=1.2, motion="grow"),
                dict(shape="sphere", color="blue", x=2.6, y=0, z=1, size=.5, motion="orbit"),
                dict(shape="sphere", color="red", x=-2.2, y=0, z=1, size=.4, motion="orbit")]),
            _scene("Màu xanh có bước sóng ngắn nên bị tán xạ mạnh hơn màu đỏ nhiều lần.", "bars", "Mức độ tán xạ",
                   bars=[dict(label="Đỏ", value=1), dict(label="Lục", value=2.4), dict(label="Lam", value=4.4)]),
            _scene("Vì vậy ánh sáng xanh đến mắt ta từ mọi hướng.", "points", "Ghi nhớ",
                   points=["Bước sóng ngắn", "Tán xạ mạnh", "Đến từ mọi hướng"])])
    elif schema is Plan:
        d = dict(phases=[dict(name="Làm quen", goal="Đăng video đầu tiên", steps=[
            dict(kind="ai", title="Tìm hiểu người chơi", detail="Họ thích gì, hỏi gì", format=""),
            dict(kind="ai", title="Chọn tư liệu cho video", detail="Dùng thứ đang có trong dự án", format=""),
            dict(kind="video", title="Game này chơi thế nào?", detail="Giới thiệu nhanh", format="short")]),
            dict(name="Đi sâu", goal="Hai video hướng dẫn", steps=[
                dict(kind="video", title="Ba mẹo cho người mới", detail="Dễ làm theo", format="long"),
                dict(kind="video", title="Lỗi người mới hay gặp", detail="Kèm cách sửa", format="short")])])
    elif schema is Knowledge:
        d = dict(summary="Người chơi thích màn ngắn.", text="Kết quả mẫu của chế độ thử.")
    elif schema is Translation:
        d = dict(title="Why is the sky blue?", description="Sample video.", tags=["science"], thumbnail_text="Why blue?", scenes=[
            dict(narration="The sky is not blue in the way you think.", heading="Why is the sky blue?", points=[], stat="", bar_labels=[]),
            dict(narration="Sunlight is a mix of many colors.", heading="Light has many colors", points=[], stat="", bar_labels=[]),
            dict(narration="Blue has a short wavelength, so it scatters far more than red.", heading="Scattering strength",
                 points=[], stat="", bar_labels=["Red", "Green", "Blue"]),
            dict(narration="So blue light reaches our eyes from every direction.", heading="Remember",
                 points=["Short wavelength", "Strong scattering", "From everywhere"], stat="", bar_labels=[])])
    elif schema is Review:
        d = dict(ok=True, score=90, issues=[])
    elif schema is Verdict:
        d = dict(ok=True, reason="Hợp mục tiêu.", fix="", ceo=False, drop=[])
    elif schema is Cuts:
        d = dict(cuts=[])
    elif schema is Package:
        d = dict(title="Vì sao bầu trời màu xanh?", thumbnail_text="Trời xanh vì sao?", description="Video mẫu do chế độ thử tạo ra.", tags=["khoa học"])
    elif schema is SkillDraft:
        d = dict(name="Skill mẫu", about="Bản mẫu", text="- Làm theo mẫu.")
    elif schema is ReportText:
        d = dict(body="Đây là báo cáo mẫu của chế độ thử.")
    return schema.model_validate(d)
