"""How a film story gets made before its shots are written: several ideas, a tested plot, then a strict first reader.
The craft guides come from story-skills by Daniel Dewhurst (MIT, app/story_skills); only their text is used, as reading for whichever AI is chosen."""
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from . import ai, db
from .schemas import M

HOME = Path(__file__).with_name("story_skills")
PACKS = ("comedy", "fantasy", "mystery-fair-play", "thriller", "romance-beats", "horror", "historical", "scifi-pipeline")
IDEAS = ("premise-workshop/references/what-if-generation", "premise-workshop/references/premise-tests")
PLOT = ("theme-craft/references/controlling-idea", "theme-craft/references/lie-truth", "theme-craft/references/antagonist-design", "scene-craft/references/try-fail", "scene-craft/references/scene-sequel")
DRAFT = ("scene-craft/references/openings", "scene-craft/references/dialogue-subtext", "scene-craft/references/exposition")
READER = ("reader-panel/references/first-page-reader", "reader-panel/references/genre-reader", "theme-craft/references/theme-audit")
GOOD = 80  # điểm của người đọc thử từ mức này thì không viết lại
DROP = ("cli", "shared conventions", "frontmatter fields", "record the form", "working-premise workflow", "word-count norms", "severity")


@lru_cache(64)
def guide(name: str, limit=7000) -> str:
    """One guide without the parts about files and commands, cut at a heading when it is long."""
    text = (HOME / f"{name}.md").read_text(encoding="utf-8")
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    text = re.sub(r"^[ \t]*```.*?^[ \t]*```[ \t]*\n?", "", text, flags=re.S | re.M)
    out = ""
    for part in re.split(r"(?m)^(?=#{1,3} )", text):
        if part.split("\n", 1)[0].strip("# ").lower().startswith(DROP):
            continue
        part = "\n".join(x for x in part.splitlines() if not re.search(r"`story [a-z]", x)).strip()
        if out and len(out) + len(part) > limit:
            break
        out += part + "\n\n"
    return out.strip()


def read(*names) -> str:
    return ("\nCẨM NANG VIẾT TRUYỆN (tiếng Anh, viết cho tiểu thuyết: lấy cách nghĩ, áp vào phim ngắn; bỏ qua mọi chỗ nói về file, lệnh, số chương):\n<cam_nang>\n"
            + "\n\n".join(guide(n) for n in names) + "\n</cam_nang>\n")


class Idea(M):
    what_if: str = Field(description="Một câu bắt đầu bằng 'Nếu như'")
    hero_wants: str = Field(description="Ai muốn điều gì, quay được thành hình")
    against: str = Field(description="Ai hoặc điều gì chặn lại, đủ sức để thắng")
    choice: str = Field(description="Hai thứ quý giá mà nhân vật phải chọn một ở cuối")
    surprise: str = Field(description="Điều người xem không đoán trước nhưng ngẫm lại thấy hợp lý")
    score: int = Field(description="0-100, chấm thật theo các phép thử")
    weak: str = Field(description="Chỗ yếu nhất")


class Ideas(M):
    options: list[Idea] = Field(description="Đúng 8 ý tưởng khác hẳn nhau")
    best: int = Field(description="Số thứ tự ý tưởng được chọn, từ 1")
    genre: Literal["comedy", "fantasy", "mystery-fair-play", "thriller", "romance-beats", "horror", "historical", "scifi-pipeline"] = Field(description="Thể loại chính của ý tưởng được chọn")

    @model_validator(mode="after")
    def some(self):
        if len(self.options) < 5 or not 1 <= self.best <= len(self.options):
            raise ValueError("cần ít nhất 5 ý tưởng và best là số thứ tự của một ý tưởng")
        return self


class Person(M):
    name: str
    model: str = Field(description="Mã mô hình trong dien_vien")
    wants: str
    flaw: str = Field(description="Một tật gây rắc rối, lộ ra bằng hành động")
    belief: str = Field(description="Điều họ tin sai lúc đầu, '' với vai phụ")
    learns: str = Field(description="Điều họ hiểu ra, '' nếu không đổi")
    talks: str = Field(description="Cách nói riêng: câu ngắn hay dài, né chuyện gì, lúc sợ thì nói sao")


class Turn(M):
    goal: str = Field(description="Ai đang cố làm gì")
    happens: str = Field(description="Chuyện gì xảy ra, thấy được trên hình, do việc trước gây ra")
    outcome: Literal["yes", "no", "yes-but", "no-and"] = Field(description="Đạt; không đạt; đạt nhưng mất giá hoặc thêm rắc rối; không đạt và tệ hơn")
    feeling: str = Field(description="Cảm xúc chính của người xem lúc này")


class Planted(M):
    plant: str = Field(description="Chi tiết cài sớm, nhìn qua tưởng bình thường")
    payoff: str = Field(description="Nó quay lại và đổi nghĩa ở đâu")


class Plot(M):
    title: str
    logline: str = Field(description="Một câu: ai, muốn gì, bị gì chặn, mất gì nếu thua")
    idea: str = Field(description="Điều truyện chứng minh: giá trị nào thắng hoặc thua, vì nhân vật làm gì")
    counter: str = Field(description="Lẽ ngược lại mà một người biết điều vẫn có thể tin")
    effect: str = Field(description="Một cảm giác duy nhất muốn để lại")
    people: list[Person] = Field(description="2-5 nhân vật, người đầu là nhân vật chính")
    turns: list[Turn]
    planted: list[Planted] = Field(description="2-4 chi tiết")
    climax: str = Field(description="Nhân vật chính tự chọn gì, trả giá gì; không ai cứu hộ, không nhờ may mắn")
    ending: str = Field(description="Hình ảnh cuối cho thấy điều gì đã đổi")

    @model_validator(mode="after")
    def tested(self):
        o = [t.outcome for t in self.turns]
        if len(o) < 4:
            raise ValueError("turns cần ít nhất 4 bước ngoặt")
        if any(o[i:i + 3] == ["yes"] * 3 for i in range(len(o))) or o.count("yes") > len(o) / 2:
            raise ValueError("turns quá dễ dàng: nhân vật phải vấp nhiều hơn, tối đa nửa số bước là 'yes' và không có ba 'yes' liền nhau")
        if len(self.people) < 2 or not self.planted:
            raise ValueError("cần ít nhất 2 nhân vật và 1 chi tiết cài trước")
        return self


class Flaw(M):
    shot: int = Field(description="Số cảnh, 0 nếu là cả truyện")
    wrong: str
    fix: str = Field(description="Sửa thế nào, cụ thể")


class Reading(M):
    score: int = Field(description="0-100. 80: xem hết và muốn kể cho bạn. 60: xem được nhưng quên ngay")
    stops_at: int = Field(description="Cảnh mà người xem muốn tắt, 0 nếu xem hết")
    flaws: list[Flaw] = Field(description="Tối đa 8 lỗi nặng nhất trước")


def _told(pid, but=0) -> list[str]:
    """What this project's films were already about, so the next one is different."""
    out = []
    for v in db.q("SELECT id,title,script FROM videos WHERE project_id=? AND script IS NOT NULL AND status!='cancelled' ORDER BY id DESC LIMIT 15", pid):
        m = db.loads(v["script"], {}).get("main") or {}
        if v["id"] != but and m.get("story"):
            out.append(f"{v['title']}: {(m.get('plot') or {}).get('logline') or m['description'][:200]}")
    return out


def plan(v, p, world: dict, system: str, lang: str, n: int, want="", avoid="") -> dict:
    """Ideas first, then one plot with setbacks, planted details and a choice that costs something."""
    from . import engine
    family = "mg-ya" if engine.for_kids(p) or re.search(r"gia đình|trẻ|thiếu nhi|học sinh|mọi lứa tuổi", p["audience"], re.I) else ""
    size = "dưới 55 giây, 2 nhân vật, 1 bối cảnh" if v["format"] == "short" else f"khoảng {n or 4} phút"
    about = {"ten_video": v["title"], "goc_nhin": v["angle"], "do_dai": size, **world, "truyen_da_lam": _told(p["id"], v["id"])}
    if avoid:
        about["truyen_bi_che_tren_video_nay"] = avoid
    ask = (f"\nYêu cầu của chủ kênh, phải theo: {want}\n" if want else "") + ("\nChủ kênh chê cốt truyện cũ của video này quá tệ. ten_video và goc_nhin chỉ cho biết chủ đề, độ dài và yêu cầu; cốt truyện trong đó phải bỏ. "
           "Truyện mới phải khác hẳn: khác điều nhân vật muốn, khác rắc rối, khác bước ngoặt, khác kết. Không đổi tên rồi kể lại.\n" if avoid else "")
    limits = ("Diễn bằng nhân vật trong dien_vien và bối cảnh trong boi_canh, không có gì khác: thứ quan trọng với truyện mà không có mô hình thì đổi truyện. Nhân vật diễn được cử chỉ, di chuyển, biểu cảm và lời nói; không cầm nắm, không đánh nhau tinh vi. "
              "Không khác biệt với truyen_da_lam thì loại. Không giảng đạo lý, không có câu chuyện 'cả nhóm đi tìm món đồ rồi hiểu ra tình bạn'.\n")
    ideas = ai.ask(Ideas, system, f"Bạn là biên kịch phim hoạt hình được khán giả yêu thích. Nghĩ 8 ý tưởng cho một phim 3D bằng {lang}, chấm thật khắt khe bằng các phép thử, rồi chọn một.\n" + limits + ask + read(*IDEAS) + engine.data(about), "ý tưởng truyện")
    best = ideas.options[ideas.best - 1]
    turns = "4-6" if v["format"] == "short" else f"{max(6, n)}-{max(8, n + 4)}"
    plot = ai.ask(Plot, system, f"Bạn là biên kịch trưởng. Từ ý tưởng đã chọn, dựng cốt truyện hoàn chỉnh cho phim 3D {size}, viết bằng {lang}: {turns} bước ngoặt, mỗi bước là hệ quả của bước trước ('vì thế', 'nhưng', không phải 'rồi'), cái giá tăng dần. "
                  "Sửa luôn chỗ yếu đã nêu. Rắc rối chính nổ ra ngay ở bước 1 hoặc 2. Một trò chỉ lặp tối đa ba lần, lần sau phải leo thang hoặc đổi nghĩa. Nhân vật tự gây ra rắc rối vì tật của mình và tự quyết định ở cao trào. Hài đến từ tính cách. Kết bất ngờ nhưng đã cài trước.\n" + limits + ask
                  + read(*PLOT, f"genre-craft/references/{ideas.genre}", *([f"genre-craft/references/{family}"] if family else []), *(["plot-structure/references/short-story-form"] if n <= 6 else []))
                  + engine.data({**about, "y_tuong_da_chon": best.model_dump(), "the_loai": ideas.genre}), "cốt truyện")
    return {**plot.model_dump(), "genre": ideas.genre}


def brief(plot: dict) -> str:
    """What the shots must be written from."""
    from . import engine
    return ("\nCỐT TRUYỆN ĐÃ CHỐT trong cot_truyen: viết cảnh đúng theo đó, đủ mọi bước ngoặt theo thứ tự, cài và trả các chi tiết trong planted, giữ cách nói riêng của từng người. Tên phim lấy theo cot_truyen. "
            "Cho thấy bằng hành động và lời nói né tránh, không để nhân vật nói thẳng bài học hay kể lại điều đang thấy trên hình.\n" + read(*DRAFT) + engine.data({"cot_truyen": plot}))


def judge(system: str, s: dict, plot: dict) -> Reading:
    """A first viewer who owes the writer nothing."""
    from . import engine
    lines = [f"{i}. [{c['place']}{', ' + c['light'] if c.get('light') else ''}; {c['camera']}] {c['speaker'] or 'Người kể'}: {c['narration']} ({', '.join(a['who'] + ' ' + '+'.join(a['actions']) for a in c['cast'])})" for i, c in enumerate(s["story"]["shots"], 1)]
    return ai.ask(Reading, system, "Bạn là khán giả khó tính xem thử phim này lần đầu, không nể người viết. Chấm câu chuyện: mở đầu có kéo vào không, có chỗ nào chùng, nhân vật có tự gây rắc rối và tự quyết định không, lời thoại có giống người thật và phân biệt được từng người không, "
                  "có buồn cười hay xúc động thật không, kết có xứng đáng không, rắc rối chính có tới trong khoảng 1/10 đầu phim không, có trò hay câu cửa miệng nào lặp quá ba lần mà không leo thang không, giờ giấc trong lời có khớp light không, có bước ngoặt nào trong cot_truyen bị bỏ hay làm nhạt không. Chỉ nêu lỗi đáng sửa.\n" + read(*READER)
                  + engine.data({"cot_truyen": plot, "phim": lines}), "đọc thử truyện")
