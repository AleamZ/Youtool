"""Shapes the AI must return. Everything downstream trusts only these validated models."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema


COVER = "2-5 từ, đọc một lần là hiểu. Không viết hoa toàn bộ. Tránh chữ dễ đọc nhầm, ví dụ đại từ 'ai' viết thành 'AI' sẽ bị hiểu là trí tuệ nhân tạo"


class M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Strategy(M):
    name: str
    audience: str
    positioning: str = Field(description="Điều khiến kênh khác biệt, không thể nhầm với kênh AI hàng loạt")
    pillars: list[str] = Field(description="3-5 trụ cột nội dung")
    format_mix: str
    phases: list[str] = Field(description="Các giai đoạn, mỗi giai đoạn có mốc đo được")
    language_notes: str = Field(description="Cách điều chỉnh cho từng thị trường")
    risks: str
    channel_description: str = Field(description="Mô tả kênh, dưới 900 ký tự")
    channel_keywords: list[str]


class Step(M):
    kind: Literal["video", "ai"] = Field(description="video: YouTool làm và đăng; ai: nghiên cứu, phân tích, ra quyết định")
    title: str
    detail: str = Field(description="Video: góc nhìn. Việc khác: cần làm gì, xong khi nào")
    format: Literal["", "long", "short"] = Field(description="Chỉ dùng cho video")


class Phase(M):
    name: str
    goal: str = Field(description="Mốc rõ ràng để biết phase đã đạt")
    steps: list[Step]


class Plan(M):
    phases: list[Phase] = Field(description="2-6 phase nhỏ, theo thứ tự làm")


class Knowledge(M):
    summary: str = Field(description="Một câu kết luận")
    text: str = Field(description="Kết quả đầy đủ")


class Idea(M):
    title: str
    angle: str = Field(description="Góc nhìn riêng và lý do người xem sẽ bấm")
    format: Literal["long", "short"]


class Ideas(M):
    ideas: list[Idea]


COLORS = ["blue", "orange", "green", "red", "yellow", "purple", "white", "gray"]
Color = Literal["blue", "orange", "green", "red", "yellow", "purple", "white", "gray"]


class Obj3D(M):
    shape: Literal["cube", "sphere", "cylinder", "cone", "torus", "monkey"]
    color: Color
    x: float
    y: float
    z: float
    size: float
    motion: Literal["none", "spin", "bounce", "orbit", "grow"]

    @field_validator("x", "y", "z", "size")
    @classmethod
    def bound(cls, v):
        return max(-10.0, min(10.0, v))


class Bar(M):
    label: str
    value: float


class Scene(M):
    narration: str = Field(description="Lời đọc của cảnh, 1-4 câu")
    visual: Literal["title", "points", "stat", "bars", "quote", "blender", "ai_video", "ai_image", "model3d", "asset"] | SkipJsonSchema[Literal["act"]]
    heading: str = Field(description="Chữ lớn trên màn hình, tối đa 60 ký tự")
    points: list[str] = Field(description="Cho 'points': 2-4 ý ngắn; nếu không thì []")
    stat: str = Field(description="Cho 'stat': con số lớn, ví dụ '73%'; nếu không thì ''")
    bars: list[Bar] = Field(description="Cho 'bars': 2-6 cột; nếu không thì []")
    objects: list[Obj3D] = Field(description="Cho 'blender': 1-8 vật thể 3D; nếu không thì []")
    video_prompt: str = Field(description="Cho 'ai_video', 'ai_image', 'model3d': mô tả cảnh quay, bức ảnh hoặc MỘT vật thể bằng tiếng Anh. Cho 'asset': số của tư liệu, hoặc m kèm số của mô hình. Nếu không thì ''")
    act: SkipJsonSchema[dict | None] = None  # cảnh nhân vật diễn, do acting.py tạo từ truyện

    @model_validator(mode="after")
    def complete(self):
        need = {"points": self.points, "stat": self.stat, "bars": self.bars, "blender": self.objects, "ai_video": self.video_prompt, "ai_image": self.video_prompt, "model3d": self.video_prompt, "asset": self.video_prompt, "act": self.act}
        if self.visual in need and not need[self.visual]:
            raise ValueError(f"cảnh '{self.visual}' thiếu dữ liệu hình")
        if not self.narration.strip():
            raise ValueError("cảnh thiếu lời đọc")
        if any(b.value < 0 for b in self.bars):
            raise ValueError("biểu đồ cột không nhận số âm")
        return self


class Script(M):
    title: str
    description: str
    tags: list[str]
    thumbnail_text: str = Field(description=COVER)
    sources: list[str] = Field(description="URL nguồn cho các số liệu; [] nếu không có")
    realistic_ai: bool = Field(description="True nếu có cảnh AI trông như thật cần khai báo với YouTube")
    scenes: list[Scene]
    story: SkipJsonSchema[dict | None] = None  # truyện gốc, để sửa lại theo yêu cầu
    plot: SkipJsonSchema[dict | None] = None  # cốt truyện mà truyện được viết theo

    @model_validator(mode="after")
    def size(self):
        if not 1 <= len(self.scenes) <= 160:
            raise ValueError("kịch bản cần 1-160 cảnh")
        return self


class TScene(M):
    narration: str
    heading: str
    points: list[str]
    stat: str
    bar_labels: list[str]


class Translation(M):
    title: str
    description: str
    tags: list[str]
    thumbnail_text: str
    scenes: list[TScene]


class Review(M):
    ok: bool
    score: int = Field(description="0-100")
    issues: list[str]


class Verdict(M):
    ok: bool
    reason: str = Field(description="Một câu cho CEO: vì sao duyệt, trả lại hoặc trình lên")
    fix: str = Field(description="Trả lại thì phải sửa gì, cụ thể; '' nếu duyệt")
    ceo: bool = Field(description="True nếu việc này phải để CEO quyết")
    drop: list[int] = Field(description="Chỉ khi duyệt danh sách: số của mục nên bỏ, các mục còn lại được dùng; nếu không thì []")


class Cut(M):
    scene: int = Field(description="Số cảnh")
    heading: str = Field(description="Chữ mới trên hình, '' để giữ nguyên")
    visual: Literal["", "title", "points", "stat", "quote"] = Field(description="Đổi kiểu thẻ chữ, '' để giữ nguyên")
    points: list[str] = Field(description="2-4 ý nếu visual là points, nếu không thì []")
    stat: str = Field(description="Con số có trong lời đọc nếu visual là stat, nếu không thì ''")


class Cuts(M):
    cuts: list[Cut] = Field(description="Chỉ những cảnh cần đổi")


class Package(M):
    title: str = Field(description="Tối đa 100 ký tự")
    thumbnail_text: str = Field(description=COVER)
    description: str
    tags: list[str]


class SkillDraft(M):
    name: str = Field(description="Tên ngắn, dưới 60 ký tự")
    about: str = Field(description="Một câu: skill giúp việc gì")
    text: str = Field(description="Nội dung Markdown")


class ReportText(M):
    body: str = Field(description="Báo cáo Markdown ngắn gọn")
